"""FinCap V2: read-only data services, research orchestration, audit and virtual trades."""
import os, re, json, math, hashlib, urllib.request, urllib.parse, urllib.error
from datetime import datetime,date,timedelta,time,timezone
from zoneinfo import ZoneInfo
from decimal import Decimal, ROUND_HALF_UP
from fastapi import Request, HTTPException
from pydantic import BaseModel, Field
from engine import analyze
IST=ZoneInfo('Asia/Kolkata')
MODEL_VERSION='logistic-v2.0'
def now(): return datetime.now(timezone.utc)
def ist_today(): return now().astimezone(IST).date()
def fingerprint(rows):
    return hashlib.sha256(json.dumps([[r[k] for k in ('date','open','high','low','close','volume','source')] for r in rows],separators=(',',':'),allow_nan=False).encode()).hexdigest()
def synthetic(source): return any(x in source.lower() for x in ['demo','synthetic','fictional'])
def upstox_get(path, token):
    # Requests are constructed only from fixed official routes and validated encoded identifiers.
    req=urllib.request.Request('https://api.upstox.com'+path,headers={'Accept':'application/json','Authorization':'Bearer '+token})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    try:
        with urllib.request.build_opener(NoRedirect).open(req,timeout=20) as r:
            raw=r.read(8_000_001)
            if len(raw)>8_000_000:raise ValueError('Response exceeds limit')
            payload=json.loads(raw)
        if payload.get('status')!='success': raise ValueError('Provider returned unsuccessful status')
        return payload['data']
    except urllib.error.HTTPError as e:
        raise HTTPException(502,f'Upstox returned HTTP {e.code}. Check key, token entitlement and rate limits.')
    except Exception:
        raise HTTPException(502,'Upstox data request failed or returned an unexpected response.')
class LinkData(BaseModel):
    symbol:str
    instrument_key:str
    kind:str='Equity'
    start:str
class Scan(BaseModel):
    symbols:list[str]=Field(min_length=1,max_length=12)
    horizon:int=5
    cost_bps:float=25
class Trade(BaseModel):
    symbol:str
    side:str
    quantity:int=Field(gt=0,le=1000000)
    price:float=Field(gt=0,le=10000000)
    fee_bps:float=Field(default=25,ge=0,le=500)
    confirmed:bool=False
class Brief(BaseModel):
    symbols:list[str]=Field(min_length=1,max_length=12)
    horizon:int=5
    cost_bps:float=25
    refresh_provider:bool=False
class ResearchContext(BaseModel):
    instrument_key:str
class Cash(BaseModel):
    amount:float=Field(gt=0,le=100000000)
def register(app,db,user,fail,sym,kind,num,day):
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS dataset_meta(user_id INTEGER REFERENCES users(id),symbol TEXT,kind TEXT,provider TEXT,instrument_key TEXT,start TEXT,updated TEXT,PRIMARY KEY(user_id,symbol));
        CREATE TABLE IF NOT EXISTS predictions(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,horizon INTEGER,anchor TEXT,issued TEXT,source TEXT,version TEXT,score REAL,signal TEXT,prefix_hash TEXT,status TEXT,entry_date TEXT,exit_date TEXT,actual REAL,correct INTEGER,UNIQUE(user_id,symbol,horizon,anchor,version));
        CREATE TABLE IF NOT EXISTS paper_cash(user_id INTEGER PRIMARY KEY REFERENCES users(id),initial_paise INTEGER,cash_paise INTEGER);
        CREATE TABLE IF NOT EXISTS paper_positions(user_id INTEGER REFERENCES users(id),symbol TEXT,quantity INTEGER,cost_paise INTEGER,PRIMARY KEY(user_id,symbol));
        CREATE TABLE IF NOT EXISTS paper_trades(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,side TEXT,qty INTEGER,price_paise INTEGER,fee_paise INTEGER,created TEXT,realized_paise INTEGER);
        ''')
    def get_rows(uid,s):
        with db() as c:
            rows=[dict(r) for r in c.execute('SELECT date,open,high,low,close,volume,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(uid,s))]
            m=c.execute('SELECT * FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
        return rows,dict(m) if m else None
    def provider_token(req):
        u=user(req)
        if not os.getenv('UPSTOX_OWNER_EMAIL') or u['email']!=os.getenv('UPSTOX_OWNER_EMAIL','').strip().lower(): fail('Data provider is restricted to the configured private owner account.',403)
        token=os.getenv('UPSTOX_ACCESS_TOKEN')
        if not token: fail('Configure UPSTOX_ACCESS_TOKEN on your local machine first.')
        return u['id'],token
    def keycheck(key):
        key=key.strip()
        if not re.fullmatch(r'(NSE_EQ|BSE_EQ|NSE_INDEX|BSE_INDEX|NSE_FO|BSE_FO|MCX_FO|NSE_COM|NSE_CD|BSE_CD|NCD_FO|BCD_FO)\|[A-Za-z0-9 .&:_/-]{1,80}',key): fail('Enter the official Upstox instrument key, e.g. NSE_EQ|ISIN.')
        return key
    def refresh(uid,token,s,key,k,start):
        end=ist_today()-timedelta(days=1) # Never ingest current, potentially incomplete candle.
        start=date.fromisoformat(day(start))
        if start>end or (end-start).days>3650: fail('Choose a start date within the last 10 years, before today.')
        path='/v3/historical-candle/'+urllib.parse.quote(key,safe='')+'/days/1/'+end.isoformat()+'/'+start.isoformat()
        result=upstox_get(path,token)
        rows=[]; seen=set(); source='Upstox V3 daily / '+key+' / adjustment unverified'
        try:
            for a in result['candles']:
                dt=date.fromisoformat(a[0][:10])
                if dt<start or dt>end or dt.isoformat() in seen: raise ValueError('Date out of range or repeated')
                o,h,l,cl=[num(a[i],.000001) for i in range(1,5)];v=num(a[5])
                if l>min(o,cl) or h<max(o,cl): raise ValueError('Invalid OHLC')
                seen.add(dt.isoformat()); rows.append((uid,s,dt.isoformat(),o,h,l,cl,v,source))
        except (KeyError,TypeError,ValueError,IndexError,HTTPException): fail('Invalid historical payload; existing data preserved.',502)
        if not rows: fail('Provider returned no completed candles; previous data preserved.',502)
        old,meta=get_rows(uid,s)
        if old and (not meta or meta['provider']!='upstox' or meta['instrument_key']!=key or meta['kind']!=k or meta['start']!=start.isoformat()): fail('Existing symbol belongs to a different dataset. Use a new alias.',409)
        # Preserve historical adjustment semantics: detect revisions via journal hash.
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            current=c.execute('SELECT count(*) FROM candles WHERE user_id=? AND symbol=?',(uid,s)).fetchone()[0]
            prev=c.execute('SELECT * FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            if current and (not prev or prev['provider']!='upstox' or prev['instrument_key']!=key or prev['kind']!=k or prev['start']!=start.isoformat()): fail('Dataset changed during refresh.',409)
            present={r[0] for r in c.execute('SELECT date FROM candles WHERE user_id=? AND symbol=?',(uid,s))}
            if not present.issubset(seen):fail('Provider response omitted previously stored dates; history preserved.',502)
            c.execute('DELETE FROM candles WHERE user_id=? AND symbol=?',(uid,s));c.executemany('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)',rows)
            c.execute('INSERT OR REPLACE INTO dataset_meta VALUES(?,?,?,?,?,?,?)',(uid,s,k,'upstox',key,start.isoformat(),now().isoformat()))
        return dict(symbol=s,count=len(rows),last=max(r[2] for r in rows),source=source)
    @app.get('/api/v2/status')
    def status(req:Request):
        u=user(req); email=u['email'];return {'provider_ready':bool(os.getenv('UPSTOX_ACCESS_TOKEN') and os.getenv('UPSTOX_OWNER_EMAIL','').strip().lower()==email),'groww_ready':bool(os.getenv('GROWW_ACCESS_TOKEN') and os.getenv('GROWW_OWNER_EMAIL','').strip().lower()==email),'model':MODEL_VERSION,'today_ist':ist_today().isoformat()}
    @app.get('/api/v2/instruments')
    def instruments(req:Request,q:str):
        _,token=provider_token(req)
        q=q.strip()
        if not 1<=len(q)<=50:fail('Enter 1–50 characters.')
        values=upstox_get('/v2/instruments/search?'+urllib.parse.urlencode({'query':q,'page_number':1,'records':20}),token)
        if not isinstance(values,list):fail('Unexpected instrument search response.',502)
        result=[]
        for item in values[:20]:
            if not isinstance(item,dict):continue
            result.append({k:item.get(k) for k in ('name','trading_symbol','instrument_key','segment','instrument_type','exchange','expiry','strike_price','lot_size','isin')})
        return result
    @app.post('/api/v2/link')
    def link(p:LinkData,req:Request):
        uid,token=provider_token(req);k=kind(p.kind);key=keycheck(p.instrument_key)
        seg=key.split('|')[0]
        if (k in ('Equity','ETF') and seg not in ('NSE_EQ','BSE_EQ')) or (k=='Index' and not seg.endswith('INDEX')) or (k in ('Futures','Options','Commodity') and not seg.endswith('FO')) or k in ('Mutual Fund','Other'): fail('Instrument segment and asset class are inconsistent or unsupported.')
        return refresh(uid,token,sym(p.symbol),key,k,p.start)
    @app.get('/api/v2/links')
    def links(req:Request):
        uid=user(req)['id']
        with db() as c:return [dict(r) for r in c.execute("SELECT * FROM dataset_meta WHERE user_id=? AND provider='upstox' ORDER BY symbol",(uid,))]
    @app.post('/api/v2/refresh')
    def refresh_all(req:Request):
        uid,token=provider_token(req)
        with db() as c: configs=[dict(r) for r in c.execute("SELECT * FROM dataset_meta WHERE user_id=? AND provider='upstox' ORDER BY symbol LIMIT 12",(uid,))]
        results=[]
        for m in configs:
            try:results.append(refresh(uid,token,m['symbol'],m['instrument_key'],m['kind'],m['start']))
            except HTTPException as e:results.append({'symbol':m['symbol'],'error':e.detail})
        return results
    def run(uid,s,horizon,cost):
        rows,meta=get_rows(uid,s)
        if not rows: fail('Import or connect a historical dataset first')
        if meta and meta['kind'] not in ('Equity','ETF','Index'): fail('Directional model supports only equity, ETF and index OHLCV. Derivatives/NAV require separate modeling.')
        try:r=analyze(rows,horizon,cost)
        except ValueError as e:fail(str(e))
        r.update(symbol=s,source=rows[-1]['source'],model_version=MODEL_VERSION)
        issued=now();local=issued.astimezone(IST);anchor=date.fromisoformat(r['as_of'])
        if synthetic(r['source']):r.update(eligible=False,signal='DEMO ONLY / NOT TRADEABLE')
        elif anchor>=local.date():r.update(eligible=False,signal='CURRENT-DAY CANDLE / NOT VERIFIED COMPLETE')
        elif (local.date()-anchor).days>7:r.update(eligible=False,signal='STALE DATA / HISTORICAL RESEARCH ONLY')
        elif not meta or meta['kind']=='Index':r.update(eligible=False,signal='RESEARCH ONLY / UNCLASSIFIED OR NON-TRADEABLE')
        # Journal every eligible data/model forecast regardless of signal; never rewrite a prior forecast.
        status='pending' if not synthetic(r['source']) and anchor<local.date() and (local.date()-anchor).days<=7 and meta and meta['kind'] in ('Equity','ETF') else 'research_only'
        with db() as c:
            c.execute('INSERT INTO runs(user_id,symbol,created,result) VALUES(?,?,?,?)',(uid,s,issued.isoformat(),json.dumps(r)))
            c.execute('INSERT OR IGNORE INTO predictions(user_id,symbol,horizon,anchor,issued,source,version,score,signal,prefix_hash,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid,s,horizon,r['as_of'],issued.isoformat(),r['source'],MODEL_VERSION,r['score'],r['signal'],fingerprint(rows),status))
        return r
    @app.post('/api/v2/scan')
    def scan(p:Scan,req:Request):
        uid=user(req)['id'];out=[]
        for s in dict.fromkeys(sym(s) for s in p.symbols):
            try:
                r=run(uid,s,p.horizon,p.cost_bps)
                out.append({k:r[k] for k in ('symbol','score','signal','as_of','source','samples','accuracy','brier','net_return','baseline_return','drawdown','eligible')})
            except HTTPException as e:out.append({'symbol':s,'error':e.detail})
        return out
    @app.get('/api/v2/journal')
    def journal(req:Request):
        uid=user(req)['id']
        with db() as c: rows=[dict(r) for r in c.execute('SELECT * FROM predictions WHERE user_id=? ORDER BY id DESC LIMIT 500',(uid,))]
        return rows
    def reconcile_uid(uid):
        with db() as c:
            predictions=[dict(r) for r in c.execute("SELECT * FROM predictions WHERE user_id=? AND status='pending'",(uid,))]
            changed=0
            for p in predictions:
                rows=[dict(r) for r in c.execute('SELECT date,open,high,low,close,volume,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(uid,p['symbol']))]
                prefix=[r for r in rows if r['date']<=p['anchor']]
                after=[r for r in rows if p['anchor']<r['date']<ist_today().isoformat()]
                status='pending';entry=exit=None;actual=correct=None
                if not prefix or fingerprint(prefix)!=p['prefix_hash']:status='invalid_data_revision'
                elif after:
                    # For daily equities, first observed session open must be after issue; never count hindsight.
                    entry=after[0]['date']; opening=datetime.combine(date.fromisoformat(entry),time(9,15),IST)
                    if datetime.fromisoformat(p['issued'])>=opening:status='retrospective'
                    elif len(after)>=p['horizon']:
                        end=after[p['horizon']-1];exit=end['date'];actual=end['close']/after[0]['open']-1;correct=int((p['score']>=.5)==(actual>0));status='resolved'
                if status!='pending':
                    c.execute('UPDATE predictions SET status=?,entry_date=?,exit_date=?,actual=?,correct=? WHERE id=? AND user_id=? AND status=\'pending\'',(status,entry,exit,actual,correct,p['id'],uid));changed+=1
        return {'updated':changed}
    @app.post('/api/v2/reconcile')
    def reconcile(req:Request):
        return reconcile_uid(user(req)['id'])
    def context_data(token,key):
        key=keycheck(key)
        result={'key':key,'retrieved':now().isoformat(),'ratios':[],'news':[],'errors':[]}
        isin=key.split('|',1)[1]
        if key.startswith(('NSE_EQ|','BSE_EQ|')) and re.fullmatch(r'IN[A-Z0-9]{10}',isin):
            try:
                data=upstox_get('/v2/fundamentals/'+isin+'/key-ratios',token)
                result['ratios']=[{k:str(r.get(k,''))[:200] for k in ('name','company_value','sector_value')} for r in data if isinstance(r,dict)]
            except (HTTPException,TypeError,ValueError) as e:result['errors'].append('Fundamentals unavailable')
        try:
            news=upstox_get('/v2/news?'+urllib.parse.urlencode({'category':'instrument_keys','instrument_keys':key,'page_size':10}),token)
            if isinstance(news,dict): items=news.get(key,[])
            else: items=[]
            result['news']=[{k:r.get(k) for k in ('heading','summary','article_link','published_time')} for r in items if isinstance(r,dict)][:10]
        except (HTTPException,TypeError,ValueError):result['errors'].append('News unavailable')
        return result
    @app.post('/api/v2/context')
    def context(p:ResearchContext,req:Request):
        uid,token=provider_token(req);return context_data(token,p.instrument_key)
    def paise(number):return int((Decimal(str(number))*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    @app.post('/api/v2/paper/start')
    def paper_start(p:Cash,req:Request):
        uid=user(req)['id'];amount=paise(p.amount)
        if amount<100:fail('Starting virtual capital must be at least ₹1.')
        with db() as c:
            try:c.execute('INSERT INTO paper_cash VALUES(?,?,?)',(uid,amount,amount))
            except Exception:fail('Paper account already initialized.',409)
        return {'ok':True}
    @app.get('/api/v2/paper')
    def paper(req:Request):
        uid=user(req)['id']
        with db() as c:
            account=c.execute('SELECT * FROM paper_cash WHERE user_id=?',(uid,)).fetchone()
            if not account:return {'initialized':False,'positions':[],'trades':[]}
            positions=[]
            for p in c.execute('SELECT * FROM paper_positions WHERE user_id=? ORDER BY symbol',(uid,)):
                mark=c.execute('SELECT date,close,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date DESC LIMIT 1',(uid,p['symbol'])).fetchone()
                usable=mark and not synthetic(mark['source']) and mark['date']<ist_today().isoformat() and (ist_today()-date.fromisoformat(mark['date'])).days<=7
                positions.append(dict(symbol=p['symbol'],quantity=p['quantity'],cost=p['cost_paise']/100,mark=mark['close'] if usable else None,mark_date=mark['date'] if usable else None))
            trades=[dict(id=p['id'],symbol=p['symbol'],side=p['side'],quantity=p['qty'],price=p['price_paise']/100,fee=p['fee_paise']/100,created=p['created'],realized=p['realized_paise']/100) for p in c.execute('SELECT * FROM paper_trades WHERE user_id=? ORDER BY id DESC LIMIT 200',(uid,))]
            return dict(initialized=True,initial=account['initial_paise']/100,cash=account['cash_paise']/100,positions=positions,trades=trades,realized=sum(p['realized_paise'] for p in c.execute('SELECT realized_paise FROM paper_trades WHERE user_id=?',(uid,)))/100)
    @app.post('/api/v2/paper/trade')
    def paper_trade(p:Trade,req:Request):
        uid=user(req)['id'];s=sym(p.symbol);side=p.side.upper()
        if side not in ('BUY','SELL') or not p.confirmed:fail('Explicitly confirm a virtual BUY or SELL; no real execution.')
        price=paise(p.price)
        if price<=0:fail('Virtual fill price must be at least ₹0.01.')
        total=price*p.quantity;fee=int((Decimal(total)*Decimal(str(p.fee_bps))/10000).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            m=c.execute('SELECT kind FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            if not m or m['kind'] not in ('Equity','ETF'):fail('Classify/import the instrument as Equity or ETF first. No derivative or margin simulation.')
            cash=c.execute('SELECT cash_paise FROM paper_cash WHERE user_id=?',(uid,)).fetchone()
            if not cash:fail('Initialize virtual capital first.')
            pos=c.execute('SELECT quantity,cost_paise FROM paper_positions WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            q,cost=(pos['quantity'],pos['cost_paise']) if pos else (0,0);bal=cash['cash_paise'];realized=0
            if side=='BUY':
                if total+fee>bal:fail('Insufficient virtual cash.')
                q+=p.quantity;cost+=total+fee;bal-=total+fee
            else:
                if p.quantity>q:fail('Cannot sell more than virtual holdings.')
                basis=int((Decimal(cost)*p.quantity/q).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
                q-=p.quantity;cost-=basis;bal+=total-fee;realized=total-fee-basis
            c.execute('UPDATE paper_cash SET cash_paise=? WHERE user_id=?',(bal,uid))
            if q:c.execute('INSERT OR REPLACE INTO paper_positions VALUES(?,?,?,?)',(uid,s,q,cost))
            else:c.execute('DELETE FROM paper_positions WHERE user_id=? AND symbol=?',(uid,s))
            c.execute('INSERT INTO paper_trades(user_id,symbol,side,qty,price_paise,fee_paise,created,realized_paise) VALUES(?,?,?,?,?,?,?,?)',(uid,s,side,p.quantity,price,fee,now().isoformat(),realized))
        return {'ok':True}
    @app.post('/api/v2/brief')
    def brief(p:Brief,req:Request):
        """Explicitly started, deterministic agent workflow. No financial orders."""
        uid=user(req)['id']; selected=list(dict.fromkeys(sym(s) for s in p.symbols))
        refreshed=[]
        if p.refresh_provider:
            _,token=provider_token(req)
            with db() as c:
                configs=[dict(r) for r in c.execute("SELECT * FROM dataset_meta WHERE user_id=? AND provider='upstox'",(uid,)) if r['symbol'] in selected]
            for m in configs:
                try:refreshed.append(refresh(uid,token,m['symbol'],m['instrument_key'],m['kind'],m['start']))
                except HTTPException as e:refreshed.append({'symbol':m['symbol'],'error':e.detail})
        outcomes=reconcile(req)
        research=scan(Scan(symbols=selected,horizon=p.horizon,cost_bps=p.cost_bps),req)
        with db() as c:
            h=[dict(r) for r in c.execute('SELECT * FROM holdings WHERE user_id=?',(uid,))]
        cash=[r for r in h if r['kind'] in ('Equity','ETF','Mutual Fund') and r['mark'] is not None]
        marked=sum(r['quantity']*r['multiplier']*r['mark'] for r in cash)
        exposures={}
        for r in cash:exposures[r['symbol']]=exposures.get(r['symbol'],0)+r['quantity']*r['multiplier']*r['mark']
        stale=sum(1 for r in h if r['mark_date'] is None or (ist_today()-date.fromisoformat(r['mark_date'])).days>7)
        warnings=[]
        if stale:warnings.append(f'{stale} holding records have missing or older-than-seven-day marks.')
        if marked and max(exposures.values())/marked>.25:warnings.append('Largest marked cash instrument exceeds 25% of marked cash exposure; concentration requires review.')
        if any(r['kind'] in ('Futures','Options','Commodity') for r in h):warnings.append('Derivative / commodity records present; margin, greeks and expiry risks are not modeled.')
        return {'as_of':now().isoformat(),'refresh':refreshed,'reconciliation':outcomes,'research':research,'risk':{'marked_cash_assets':marked,'stale_records':stale,'warnings':warnings},'notes':['Workflow is explicitly initiated, not autonomous background scheduling.','Company news and fundamentals are separate context and not incorporated into model score.','No order placement or automatic action.']}
    run.get_rows=get_rows
    run.refresh=refresh
    run.reconcile_uid=reconcile_uid
    run.context_data=context_data
    return run
