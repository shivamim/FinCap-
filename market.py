"""V4: instrument universe, read-only provider snapshots, provenance and durable refresh queue."""
import csv, io, json, os, re, threading, time, urllib.parse, math
from datetime import datetime,timezone,date,timedelta
from fastapi import Request,HTTPException
from pydantic import BaseModel,Field
import v2

def ts():return datetime.now(timezone.utc).isoformat()
def key(k):
    if not re.fullmatch(r'(NSE_EQ|BSE_EQ|NSE_INDEX|BSE_INDEX|NSE_FO|BSE_FO|MCX_FO|NSE_COM|NCD_FO|BCD_FO)\|[A-Za-z0-9 .&:_/-]{1,80}',k):raise ValueError('Invalid instrument key')
    return k
class Universe(BaseModel):
    csv:str=Field(min_length=1,max_length=2000000)
class Batch(BaseModel):
    symbols:list[str]=Field(min_length=1,max_length=100)
    start:str
class Quotes(BaseModel):symbols:list[str]=Field(min_length=1,max_length=100)
class Chain(BaseModel):instrument_key:str;expiry:str
class Action(BaseModel):symbol:str
class Quality(BaseModel):symbol:str
def register_market(app,db,user,fail,sym,kind,v2_run):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS instruments(user_id INTEGER REFERENCES users(id),symbol TEXT,key TEXT,kind TEXT,sector TEXT,source TEXT,PRIMARY KEY(user_id,symbol),UNIQUE(user_id,key));
      CREATE TABLE IF NOT EXISTS quote_snapshots(user_id INTEGER REFERENCES users(id),symbol TEXT,price REAL,previous_close REAL,volume REAL,retrieved TEXT,PRIMARY KEY(user_id,symbol));
      CREATE TABLE IF NOT EXISTS provider_context(user_id INTEGER REFERENCES users(id),symbol TEXT,category TEXT,retrieved TEXT,payload TEXT,PRIMARY KEY(user_id,symbol,category));
      CREATE TABLE IF NOT EXISTS refresh_tasks(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,key TEXT,kind TEXT,start TEXT,status TEXT,attempts INTEGER DEFAULT 0,created TEXT,updated TEXT,error TEXT);
      CREATE INDEX IF NOT EXISTS refresh_queue ON refresh_tasks(status,id);
    ''')
    def owner(uid):
        with db() as c:r=c.execute('SELECT email FROM users WHERE id=?',(uid,)).fetchone()
        return os.getenv('UPSTOX_ACCESS_TOKEN') if r and r['email']==os.getenv('UPSTOX_OWNER_EMAIL','').strip().lower() else None
    def token(uid):
        t=owner(uid)
        if not t:fail('Configure your private Upstox token and owner email first.',403)
        return t
    def get_inst(uid,s):
        with db() as c:
            r=c.execute('SELECT symbol,key,kind,sector,source FROM instruments WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            if r:return dict(r)
            r=c.execute("SELECT symbol,instrument_key key,kind FROM dataset_meta WHERE user_id=? AND symbol=? AND provider='upstox'",(uid,s)).fetchone()
            return dict(r) if r else None
    def context_put(uid,s,cat,p):
        with db() as c:c.execute('INSERT OR REPLACE INTO provider_context VALUES(?,?,?,?,?)',(uid,s,cat,ts(),json.dumps(p,allow_nan=False)))
    @app.post('/api/v4/universe')
    def import_universe(p:Universe,req:Request):
        uid=user(req)['id'];reader=csv.DictReader(io.StringIO(p.csv.lstrip('\ufeff')))
        if not reader.fieldnames or not {'symbol','instrument_key','kind','source'}.issubset(reader.fieldnames):fail('Headers: symbol,instrument_key,kind,sector,source')
        rows=[];seen=set();keys=set()
        for r in reader:
            if len(rows)>=5000:fail('Max 5,000 instruments per import')
            try:s=sym(r['symbol']);k=key(r['instrument_key']);cat=kind(r['kind']);src=r['source'].strip()[:160]
            except (TypeError,ValueError):fail('Invalid row in universe')
            seg=k.split('|')[0]
            if cat in ('Equity','ETF') and seg not in ('NSE_EQ','BSE_EQ') or cat=='Index' and not seg.endswith('INDEX') or cat in ('Futures','Options','Commodity') and not seg.endswith('FO') or cat in ('Other','Mutual Fund'):fail('Inconsistent or unsupported provider instrument class')
            if s in seen or k in keys or not src:fail('Duplicate aliases/keys or missing source')
            seen.add(s);keys.add(k);rows.append((uid,s,k,cat,(r.get('sector') or '').strip()[:80],src))
        if not rows:fail('No instruments')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for r in rows:
                old=c.execute('SELECT key,kind FROM instruments WHERE user_id=? AND symbol=?',(uid,r[1])).fetchone()
                linked=c.execute('SELECT instrument_key,kind,provider FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,r[1])).fetchone()
                if old and (old['key']!=r[2] or old['kind']!=r[3]) or linked and (linked['provider']!='upstox' or linked['instrument_key']!=r[2] or linked['kind']!=r[3]):fail('Alias already belongs to a different dataset or key: '+r[1],409)
                try:c.execute('INSERT INTO instruments VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,symbol) DO UPDATE SET sector=excluded.sector,source=excluded.source',r)
                except Exception:fail('Duplicate provider instrument key',409)
        return {'count':len(rows)}
    @app.get('/api/v4/universe')
    def universe(req:Request,q:str='',offset:int=0):
        uid=user(req)['id'];offset=max(0,min(offset,5000));q=q[:80]
        with db() as c:
            rows=[dict(r) for r in c.execute('SELECT i.*,q.price,q.previous_close,q.retrieved FROM instruments i LEFT JOIN quote_snapshots q ON i.user_id=q.user_id AND i.symbol=q.symbol WHERE i.user_id=? AND i.symbol LIKE ? ORDER BY i.symbol LIMIT 100 OFFSET ?',(uid,'%'+q+'%',offset))]
            count=c.execute('SELECT count(*) FROM instruments WHERE user_id=? AND symbol LIKE ?',(uid,'%'+q+'%')).fetchone()[0]
        return {'rows':rows,'total':count,'offset':offset}
    @app.post('/api/v4/refresh')
    def enqueue(p:Batch,req:Request):
        uid=user(req)['id'];token(uid)
        try:start=date.fromisoformat(p.start)
        except ValueError:fail('Invalid start date')
        if not start or not 0<(v2.ist_today()-start).days<=3650:fail('Choose a historical start date within ten years.')
        configs=[]
        for s in dict.fromkeys(sym(i) for i in p.symbols):
            i=get_inst(uid,s)
            if not i:fail('Unknown instrument: '+s)
            configs.append((s,i['key'],i['kind']))
        queued=0
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for s,k,cat in configs:
                if c.execute("SELECT 1 FROM refresh_tasks WHERE user_id=? AND symbol=? AND status IN ('queued','running')",(uid,s)).fetchone():continue
                c.execute("INSERT INTO refresh_tasks(user_id,symbol,key,kind,start,status,created,updated) VALUES(?,?,?,?,?,'queued',?,?)",(uid,s,k,cat,start.isoformat(),ts(),ts()));queued+=1
        return {'queued':queued}
    @app.get('/api/v4/tasks')
    def tasks(req:Request):
        with db() as c:return [dict(r) for r in c.execute('SELECT id,symbol,status,attempts,updated,error FROM refresh_tasks WHERE user_id=? ORDER BY id DESC LIMIT 200',(user(req)['id'],))]
    def step():
        with db() as c:
            c.execute('BEGIN IMMEDIATE');cut=(datetime.now(timezone.utc)-timedelta(minutes=15)).isoformat()
            c.execute("UPDATE refresh_tasks SET status='failed',error='Interrupted request',updated=? WHERE status='running' AND updated<?",(ts(),cut))
            r=c.execute("SELECT * FROM refresh_tasks WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if not r:return False
            r=dict(r);c.execute("UPDATE refresh_tasks SET status='running',attempts=attempts+1,updated=? WHERE id=?",(ts(),r['id']))
        try:
            t=token(r['user_id']);v2_run.refresh(r['user_id'],t,r['symbol'],r['key'],r['kind'],r['start'])
            status='completed';err=None
        except HTTPException as e:status='failed';err=str(e.detail)[:300]
        except Exception:status='failed';err='Unexpected provider refresh failure'
        with db() as c:c.execute('UPDATE refresh_tasks SET status=?,updated=?,error=? WHERE id=?',(status,ts(),err,r['id']))
        return True
    @app.post('/api/v4/quotes')
    def quotes(p:Quotes,req:Request):
        uid=user(req)['id'];t=token(uid); mapping={}
        for s in dict.fromkeys(sym(i) for i in p.symbols):
            i=get_inst(uid,s)
            if i:mapping[i['key']]=s
            else:fail('Unknown instrument: '+s)
        out=v2.upstox_get('/v3/market-quote/ltp?'+urllib.parse.urlencode({'instrument_key':','.join(mapping)}),t)
        if not isinstance(out,dict):fail('Invalid quote payload',502)
        values=[];stamp=ts()
        for r in out.values():
            if not isinstance(r,dict) or r.get('instrument_token') not in mapping:continue
            try:
                price=float(r['last_price']);prev=float(r['cp']);vol=float(r.get('volume',0))
                if not all(math.isfinite(x) and x>=0 for x in (price,prev,vol)) or price<=0:continue
            except (ValueError,TypeError,KeyError):continue
            values.append((uid,mapping[r['instrument_token']],price,prev,vol,stamp))
        with db() as c:c.executemany('INSERT OR REPLACE INTO quote_snapshots VALUES(?,?,?,?,?,?)',values)
        return {'retrieved':stamp,'quotes':[{'symbol':s,'price':p,'previous_close':pc,'volume':v} for _,s,p,pc,v,_ in values],'missing':sorted(set(mapping.values())-{r[1] for r in values}),'note':'Provider snapshot retrieval time, not exchange trade timestamp; no automatic fill.'}
    @app.get('/api/v4/quotes')
    def saved_quotes(req:Request):
        with db() as c:return [dict(r) for r in c.execute('SELECT symbol,price,previous_close,volume,retrieved FROM quote_snapshots WHERE user_id=? ORDER BY symbol LIMIT 5000',(user(req)['id'],))]
    @app.get('/api/v4/calendar')
    def calendar(req:Request):
        uid=user(req)['id'];out=v2.upstox_get('/v2/market/holidays',token(uid));context_put(uid,'MARKET','holidays',out)
        return {'retrieved':ts(),'holidays':out,'note':'Current-year provider calendar; special sessions require validation.'}
    @app.post('/api/v4/actions')
    def actions(p:Action,req:Request):
        uid=user(req)['id'];s=sym(p.symbol);i=get_inst(uid,s)
        if not i or not re.fullmatch(r'(NSE_EQ|BSE_EQ)\|IN[A-Z0-9]{10}',i['key']):fail('Linked equity ISIN required')
        out=v2.upstox_get('/v2/fundamentals/'+i['key'].split('|')[1]+'/corporate-actions',token(uid));context_put(uid,s,'actions',out)
        return {'symbol':s,'retrieved':ts(),'actions':out,'note':'Corporate actions are recorded; prices are not automatically adjusted. Verify adjustment convention.'}
    @app.post('/api/v4/options')
    def chain(p:Chain,req:Request):
        uid=user(req)['id']
        try:k=key(p.instrument_key);expiry=date.fromisoformat(p.expiry)
        except ValueError:fail('Invalid instrument key or expiry')
        if expiry<v2.ist_today() or not k.startswith(('NSE_INDEX|','NSE_EQ|','BSE_EQ|','BSE_INDEX|')):fail('Use current/future expiry and eligible underlying')
        out=v2.upstox_get('/v2/option/chain?'+urllib.parse.urlencode({'instrument_key':k,'expiry_date':p.expiry}),token(uid))
        if not isinstance(out,list):fail('Unexpected option chain',502)
        return {'retrieved':ts(),'chain':out[:500],'note':'Provider snapshot, not validated pricing or an execution signal.'}
    @app.post('/api/v4/quality')
    def quality(p:Quality,req:Request):
        uid=user(req)['id'];s=sym(p.symbol);rows,m=v2_run.get_rows(uid,s)
        if not rows:fail('Dataset not found',404)
        issues=[];age=(v2.ist_today()-date.fromisoformat(rows[-1]['date'])).days
        for a,b in zip(rows,rows[1:]):
            gap=(date.fromisoformat(b['date'])-date.fromisoformat(a['date'])).days;change=b['close']/a['close']-1
            if gap>7:issues.append({'date':b['date'],'type':'calendar gap','value':gap})
            if abs(change)>.30:issues.append({'date':b['date'],'type':'large return / potential action','value':round(change,5)})
        return {'symbol':s,'kind':m['kind'] if m else 'Unclassified','rows':len(rows),'last':rows[-1]['date'],'age_days':age,'source':rows[-1]['source'],'flags':issues[:200],'total_flags':len(issues),'hash':v2.fingerprint(rows),'note':'Heuristic only; does not certify exchange calendar or genuine market data.'}
    stop=threading.Event();thread=None;maintenance=None
    def loop():
        while not stop.is_set():
            try:
                step()
                if maintenance:maintenance()
            except Exception:
                import logging
                logging.getLogger('fincap.market').exception('Market worker operation failed')
            stop.wait(3)
    def startup():
        nonlocal thread
        if os.getenv('FINCAP_SCHEDULER','1')!='0':stop.clear();thread=threading.Thread(target=loop,name='market-refresh',daemon=True);thread.start()
    def shutdown():
        stop.set()
        if thread:thread.join(2)
    def set_maintenance(fn):
        nonlocal maintenance
        maintenance=fn
    return dict(startup=startup,shutdown=shutdown,step=step,owner=owner,get_inst=get_inst,set_maintenance=set_maintenance)
