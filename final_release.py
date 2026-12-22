"""V10 catalog, descriptive NAV analytics and per-user release readiness."""
import gzip,io,json,math,re,urllib.request
from datetime import datetime,timezone,date
from fastapi import Request
from pydantic import BaseModel,Field
from market import key
from v2 import IST,synthetic
EXCHANGES={'NSE','BSE','MCX'}
BASE='https://assets.upstox.com/market-quote/instruments/exchange/'
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def download(exchange):
    if exchange not in EXCHANGES:raise ValueError('Unsupported exchange')
    req=urllib.request.Request(BASE+exchange+'.json.gz',headers={'Accept':'application/gzip'})
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as res:
        raw=res.read(24_000_001)
    if len(raw)>24_000_000:raise ValueError('Compressed catalog too large')
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as file:payload=file.read(128_000_001)
    if len(payload)>128_000_000:raise ValueError('Expanded catalog too large')
    return json.loads(payload)
def stamp():return datetime.now(timezone.utc).isoformat()
def clean_catalog(payload,ex):
    if not isinstance(payload,list) or not 0<len(payload)<=300000:raise ValueError('Unexpected instrument payload')
    out={};skipped=0
    for r in payload:
        try:
            k=key(r['instrument_key'])
            segment=k.split('|')[0];typ=r['instrument_type'];name=str(r['name'])[:160];symbol=str(r['trading_symbol'])[:150]
            if r['exchange']!=ex or r['segment']!=segment or not name or not symbol:raise ValueError()
            if segment in ('NSE_EQ','BSE_EQ') and typ=='EQ':cat='Cash / verify equity or ETF'
            elif segment.endswith('INDEX') and typ=='INDEX':cat='Index'
            elif segment.endswith('FO') and typ=='FUT':cat='Futures'
            elif segment.endswith('FO') and typ in ('CE','PE'):cat='Options'
            else:raise ValueError()
            exp=r.get('expiry');expiry=None
            if cat in ('Futures','Options'):
                expiry=datetime.fromtimestamp(float(exp)/1000,timezone.utc).astimezone(IST).date().isoformat()
                if expiry<datetime.now(IST).date().isoformat():raise ValueError()
            lot=float(r.get('lot_size',1))
            if not math.isfinite(lot) or lot<=0 or lot>1e9:raise ValueError()
            strike=float(r['strike_price']) if cat=='Options' else None
            if strike is not None and (not math.isfinite(strike) or strike<=0):raise ValueError()
            value=(k,ex,segment,typ,symbol,name,cat,expiry,lot,strike)
            if k in out and out[k]!=value:raise RuntimeError('conflicting catalog key')
            out[k]=value
        except (KeyError,TypeError,ValueError,OverflowError,OSError):skipped+=1
    if not out:raise ValueError('No supported instruments')
    return list(out.values()),skipped
class Sync(BaseModel):exchange:str
class Track(BaseModel):
    instrument_key:str
    alias:str
    kind:str
class Nav(BaseModel):symbol:str
def register_final(app,db,user,fail,sym,market):
    with db() as c:c.executescript('''
    CREATE TABLE IF NOT EXISTS exchange_catalog(user_id INTEGER REFERENCES users(id),key TEXT,exchange TEXT,segment TEXT,instrument_type TEXT,symbol TEXT,name TEXT,category TEXT,expiry TEXT,lot REAL,strike REAL,PRIMARY KEY(user_id,key));
    CREATE INDEX IF NOT EXISTS exchange_catalog_search ON exchange_catalog(user_id,exchange,symbol);
    CREATE TABLE IF NOT EXISTS catalog_sync(user_id INTEGER REFERENCES users(id),exchange TEXT,retrieved TEXT,count INTEGER,skipped INTEGER,PRIMARY KEY(user_id,exchange));
    ''')
    @app.post('/api/v10/catalog/sync')
    def sync(p:Sync,req:Request):
        uid=user(req)['id'];ex=p.exchange.upper()
        if not market['owner'](uid):fail('Configure the private market-data owner first',403)
        if ex not in EXCHANGES:fail('Choose NSE, BSE or MCX')
        with db() as c:
            prior=c.execute('SELECT retrieved FROM catalog_sync WHERE user_id=? AND exchange=?',(uid,ex)).fetchone()
        if prior and (datetime.now(timezone.utc)-datetime.fromisoformat(prior[0])).total_seconds()<300:fail('Wait five minutes between successful catalog downloads',429)
        try:rows,skipped=clean_catalog(download(ex),ex)
        except Exception:fail('Catalog download or validation failed; previous catalog preserved',502)
        t=stamp()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            c.execute('DELETE FROM exchange_catalog WHERE user_id=? AND exchange=?',(uid,ex))
            c.executemany('INSERT INTO exchange_catalog VALUES(?,?,?,?,?,?,?,?,?,?,?)',[(uid,*r) for r in rows])
            c.execute('INSERT OR REPLACE INTO catalog_sync VALUES(?,?,?,?,?)',(uid,ex,t,len(rows),skipped))
        return {'exchange':ex,'retrieved':t,'count':len(rows),'skipped':skipped}
    @app.get('/api/v10/catalog')
    def catalog(req:Request,q:str='',exchange:str='',offset:int=0):
        uid=user(req)['id'];q=q[:80];offset=max(0,min(offset,300000));ex=exchange.upper()
        if ex and ex not in EXCHANGES:fail('Invalid exchange')
        with db() as c:
            args=(uid,ex,ex,'%'+q+'%','%'+q+'%','%'+q+'%')
            where="WHERE user_id=? AND (?='' OR exchange=?) AND (symbol LIKE ? OR name LIKE ? OR key LIKE ?)"
            rows=[dict(r) for r in c.execute('SELECT key,exchange,segment,instrument_type,symbol,name,category,expiry,lot,strike FROM exchange_catalog '+where+' ORDER BY exchange,symbol,key LIMIT 75 OFFSET ?',(*args,offset))]
            total=c.execute('SELECT count(*) FROM exchange_catalog '+where,args).fetchone()[0]
            return {'rows':rows,'total':total,'offset':offset,'sync':[dict(r) for r in c.execute('SELECT exchange,retrieved,count,skipped FROM catalog_sync WHERE user_id=?',(uid,))]}
    @app.post('/api/v10/catalog/track')
    def track(p:Track,req:Request):
        uid=user(req)['id'];alias=sym(p.alias)
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            r=c.execute('SELECT * FROM exchange_catalog WHERE user_id=? AND key=?',(uid,p.instrument_key)).fetchone()
            if not r:fail('Catalog instrument not found',404)
            allowed=('Equity','ETF') if r['category']=='Cash / verify equity or ETF' else (r['category'],)
            if p.kind not in allowed:fail('Select a compatible instrument class')
            if r['expiry'] and r['expiry']<datetime.now(IST).date().isoformat():fail('Expired contract; refresh catalog')
            old=c.execute('SELECT key,kind FROM instruments WHERE user_id=? AND symbol=?',(uid,alias)).fetchone()
            meta=c.execute('SELECT provider,instrument_key,kind FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,alias)).fetchone()
            existing=c.execute('SELECT symbol FROM instruments WHERE user_id=? AND key=?',(uid,p.instrument_key)).fetchone()
            if old and (old['key']!=p.instrument_key or old['kind']!=p.kind) or meta and (meta['provider']!='upstox' or meta['instrument_key']!=p.instrument_key or meta['kind']!=p.kind) or existing and existing['symbol']!=alias:fail('Existing alias or key conflicts; choose its original alias',409)
            c.execute('INSERT OR IGNORE INTO instruments VALUES(?,?,?,?,?,?)',(uid,alias,p.instrument_key,p.kind,'','Upstox BOD catalog; classification reviewed by user'))
        return {'symbol':alias,'kind':p.kind,'key':p.instrument_key}
    @app.post('/api/v10/nav')
    def nav(p:Nav,req:Request):
        uid=user(req)['id'];s=sym(p.symbol)
        with db() as c:
            m=c.execute('SELECT kind FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            rows=[dict(r) for r in c.execute('SELECT date,open,high,low,close,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(uid,s))]
        if not m or m['kind']!='Mutual Fund' or len(rows)<2:fail('Import at least two NAV observations as Mutual Fund')
        if any(not (r['open']==r['high']==r['low']==r['close']) for r in rows):fail('NAV imports require open=high=low=close=NAV')
        first,last=rows[0],rows[-1];days=(date.fromisoformat(last['date'])-date.fromisoformat(first['date'])).days
        peak=first['close'];draw=0
        for r in rows:
            peak=max(peak,r['close']);draw=min(draw,r['close']/peak-1)
        ret=last['close']/first['close']-1
        periods=[]
        for n in (30,90,180,365,1095):
            target=date.fromisoformat(last['date']).toordinal()-n
            history=[r for r in rows if date.fromisoformat(r['date']).toordinal()<=target]
            anchor=history[-1] if history else None
            periods.append({'calendar_days':n,'anchor':anchor['date'] if anchor else None,'return':last['close']/anchor['close']-1 if anchor and target-date.fromisoformat(anchor['date']).toordinal()<=7 else None})
        return {'symbol':s,'observations':len(rows),'first':first['date'],'last':last['date'],'latest_nav':last['close'],'total_return':ret,'annualized_return':(1+ret)**(365.25/days)-1 if days>=365 else None,'max_drawdown':draw,'periods':periods,'synthetic':any(synthetic(r['source']) for r in rows),'source':last['source'],'note':'Descriptive NAV changes only. Distributions, loads, taxes and missing NAVs may alter actual returns; no forecast or executable signal.'}
    @app.get('/api/v10/readiness')
    def readiness(req:Request):
        uid=user(req)['id']
        with db() as c:
            def count(t,where=''):return c.execute('SELECT count(*) FROM '+t+' WHERE user_id=? '+where,(uid,)).fetchone()[0]
            return {'catalog_instruments':count('exchange_catalog'),'linked_datasets':count('dataset_meta',"AND provider='upstox'"),'forecast_observations':count('predictions',"AND status='resolved' AND source LIKE 'Upstox V3 daily / %'"),'queued_data':count('refresh_tasks',"AND status IN ('queued','running')"),'failed_data':count('refresh_tasks',"AND status='failed'"),'completed_research':count('agent_jobs',"AND status='completed'"),'provider_configured':bool(market['owner'](uid)),'note':'Configuration and observed counts only; not certification of provider access, security or profitability.'}
