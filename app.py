import csv,io, json,math,os,re,secrets,sqlite3,hashlib,hmac,time,urllib.request,urllib.error
from pathlib import Path
from datetime import date
from contextlib import contextmanager,asynccontextmanager
from fastapi import FastAPI,Request,HTTPException
from fastapi.responses import FileResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel
from engine import analyze
ROOT=Path(__file__).parent; DB=Path(os.getenv('FINMATE_DB',str(ROOT/'data'/'finmate.sqlite3'))); DB.parent.mkdir(parents=True,exist_ok=True)
@asynccontextmanager
async def lifespan(app):
    if PRIVATE:
        with db() as c:c.execute('DELETE FROM sessions')
    agent_service['startup']();market_service['startup']()
    try:yield
    finally:market_service['shutdown']();agent_service['shutdown']()
app=FastAPI(title='FinCap AI',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
PRIVATE=os.getenv('FINCAP_PRIVATE_MODE')=='1'
if PRIVATE:
    public_origin=os.getenv('FINCAP_PUBLIC_ORIGIN','')
    if not re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?',public_origin) or os.getenv('FINMATE_HTTPS')!='1' or not os.getenv('FINCAP_OWNER_EMAIL'):
        raise RuntimeError('Private deployment requires HTTPS origin, secure-cookie setting and owner email')
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=[public_origin.split('://')[1].split(':')[0],'localhost','127.0.0.1'])
@contextmanager
def db():
    c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=15000')
    try:
        yield c; c.commit()
    except: c.rollback(); raise
    finally: c.close()
with db() as c:
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,expires INTEGER);
    CREATE TABLE IF NOT EXISTS holdings(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,kind TEXT,quantity REAL,average REAL,mark REAL,multiplier REAL,mark_date TEXT,source TEXT);
    CREATE TABLE IF NOT EXISTS watchlist(user_id INTEGER REFERENCES users(id),symbol TEXT,kind TEXT,PRIMARY KEY(user_id,symbol,kind));
    CREATE TABLE IF NOT EXISTS candles(user_id INTEGER REFERENCES users(id),symbol TEXT,date TEXT,open REAL,high REAL,low REAL,close REAL,volume REAL,source TEXT,PRIMARY KEY(user_id,symbol,date));
    CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,created TEXT,result TEXT);
    CREATE TABLE IF NOT EXISTS profile(user_id INTEGER PRIMARY KEY REFERENCES users(id),goal TEXT,risk TEXT);
    ''')
KINDS=['Equity','ETF','Mutual Fund','Futures','Options','Commodity','Index','Other']
@app.middleware('http')
async def protect(req,call_next):
    if req.method not in ('GET','HEAD','OPTIONS'):
        origin=req.headers.get('origin'); host=req.headers.get('host','')
        if origin and origin not in ((public_origin,) if PRIVATE else (f'http://{host}',f'https://{host}')): return JSONResponse({'detail':'Cross-origin request blocked'},403)
        try: size=int(req.headers.get('content-length','0'))
        except ValueError:return JSONResponse({'detail':'Invalid Content-Length'},400)
        if size<0:return JSONResponse({'detail':'Invalid Content-Length'},400)
        if size>8_000_000:return JSONResponse({'detail':'File too large (8 MB max)'},413)
    res=await call_next(req); res.headers['Cache-Control']='no-store';
    if PRIVATE:res.headers['Strict-Transport-Security']='max-age=31536000';
    res.headers['X-Content-Type-Options']='nosniff'; res.headers['X-Frame-Options']='DENY'; res.headers['Referrer-Policy']='no-referrer'; res.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"; return res

def fail(msg,status=400): raise HTTPException(status,msg)
def user(req):
    token=req.cookies.get('finmate_session',''); digest=hashlib.sha256(token.encode()).hexdigest()
    with db() as c: row=c.execute('SELECT users.id,email FROM sessions JOIN users ON user_id=users.id WHERE token=? AND expires>?',(digest,int(time.time()))).fetchone()
    if not row or PRIVATE and row['email']!=os.getenv('FINCAP_OWNER_EMAIL','').strip().lower(): fail('Please sign in',401)
    return dict(row)
def password(p,salt=None):
    salt=salt or secrets.token_hex(16); return salt+'$'+hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),600000).hex()
class Credentials(BaseModel): email:str; password:str; code:str=''
attempts={}
def login_guard(req):
    import time as _time
    k=hashlib.sha256((req.client.host if req.client else 'local').encode()).hexdigest(); now=int(_time.time())
    with db() as c:
        c.execute('BEGIN IMMEDIATE');c.execute('DELETE FROM auth_attempts WHERE at<?',(now-60,))
        if c.execute('SELECT count(*) FROM auth_attempts WHERE ip_hash=?',(k,)).fetchone()[0]>=20:fail('Too many attempts. Try again in a minute.',429)
        c.execute('INSERT INTO auth_attempts VALUES(?,?)',(k,now))
def session(uid,email):
    raw=secrets.token_urlsafe(32); digest=hashlib.sha256(raw.encode()).hexdigest()
    with db() as c:
        c.execute('DELETE FROM sessions WHERE expires<?',(int(time.time()),)); c.execute('INSERT INTO sessions VALUES(?,?,?)',(digest,uid,int(time.time())+86400*7))
    res=JSONResponse({'email':email}); res.set_cookie('finmate_session',raw,httponly=True,samesite='strict',secure=os.getenv('FINMATE_HTTPS')=='1',max_age=86400*7); return res
@app.post('/api/signup')
def signup(data:Credentials,req:Request):
    if PRIVATE:fail('Public signup disabled; use local owner setup.',403)
    login_guard(req); e=data.email.strip().lower(); p=data.password
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',e) or len(e)>254 or not 10<=len(p)<=128: fail('Valid email and password of 10–128 characters required')
    try:
        with db() as c: uid=c.execute('INSERT INTO users(email,password) VALUES(?,?)',(e,password(p))).lastrowid
    except sqlite3.IntegrityError: fail('Account already exists',409)
    return session(uid,e)
@app.post('/api/login')
def login(data:Credentials,req:Request):
    login_guard(req); e=data.email.strip().lower()
    if len(data.password)>128 or PRIVATE and e!=os.getenv('FINCAP_OWNER_EMAIL','').strip().lower(): fail('Invalid credentials',401)
    with db() as c: row=c.execute('SELECT * FROM users WHERE email=?',(e,)).fetchone()
    if not row or not hmac.compare_digest(row['password'],password(data.password,row['password'].split('$')[0])): fail('Invalid credentials',401)
    verify_mfa(row['id'],data.code)
    return session(row['id'],e)
@app.post('/api/logout')
def logout(req:Request):
    with db() as c: c.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(req.cookies.get('finmate_session','').encode()).hexdigest(),))
    res=JSONResponse({'ok':True});res.delete_cookie('finmate_session');return res
@app.get('/api/me')
def me(req:Request): return user(req)
def sym(s):
    s=str(s).strip().upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9 ._&:/-]{0,79}',s): fail('Invalid instrument symbol')
    return s
def num(x,minimum=0):
    try: v=float(x)
    except (ValueError,TypeError): fail('Invalid numeric value')
    if not math.isfinite(v) or v<minimum or abs(v)>1e12: fail('Numeric value out of range')
    return v
def day(x):
    try: d=date.fromisoformat(str(x)); assert d<=date.today(); return d.isoformat()
    except: fail('Use a valid past or current YYYY-MM-DD date')
def kind(x):
    if x not in KINDS: fail('Invalid asset class')
    return x
class Holding(BaseModel): symbol:str;kind:str='Equity';quantity:float;average:float;mark:float|None=None;multiplier:float=1;mark_date:str|None=None;source:str='Manual'
def holding_values(h):
    k=kind(h.kind); q=num(h.quantity,-1e12 if k in ('Futures','Options','Commodity') else 0)
    if q==0: fail('Quantity cannot be zero')
    mark=num(h.mark) if h.mark is not None else None; md=day(h.mark_date) if h.mark_date else None
    if mark is not None and not md: fail('Mark date required when mark price is supplied')
    return (sym(h.symbol),k,q,num(h.average),mark,num(h.multiplier,.000001),md,h.source[:100])
@app.get('/api/holdings')
def holdings(req:Request):
    uid=user(req)['id']
    with db() as c: return [dict(r) for r in c.execute('SELECT * FROM holdings WHERE user_id=? ORDER BY id DESC',(uid,))]
@app.post('/api/holdings')
def add(h:Holding,req:Request):
    uid=user(req)['id'];vals=holding_values(h)
    with db() as c: c.execute('INSERT INTO holdings(user_id,symbol,kind,quantity,average,mark,multiplier,mark_date,source) VALUES(?,?,?,?,?,?,?,?,?)',(uid,*vals))
    return {'ok':True}
@app.put('/api/holdings/{id}')
def edit(id:int,h:Holding,req:Request):
    uid=user(req)['id']; vals=holding_values(h)
    with db() as c:
        if not c.execute('UPDATE holdings SET symbol=?,kind=?,quantity=?,average=?,mark=?,multiplier=?,mark_date=?,source=? WHERE id=? AND user_id=?',(*vals,id,uid)).rowcount: fail('Holding not found',404)
    return {'ok':True}
@app.delete('/api/holdings/{id}')
def delete(id:int,req:Request):
    with db() as c: c.execute('DELETE FROM holdings WHERE id=? AND user_id=?',(id,user(req)['id']))
    return {'ok':True}
class ImportHoldings(BaseModel): rows:list[Holding]
@app.post('/api/holdings/import')
def import_holdings(p:ImportHoldings,req:Request):
    uid=user(req)['id']; rows=[holding_values(h) for h in p.rows]
    if not 1<=len(rows)<=500: fail('Import 1–500 holdings')
    with db() as c: c.executemany('INSERT INTO holdings(user_id,symbol,kind,quantity,average,mark,multiplier,mark_date,source) VALUES(?,?,?,?,?,?,?,?,?)',[(uid,*r) for r in rows])
    return {'count':len(rows)}
@app.get('/api/groww/preview')
def groww(req:Request):
    u=user(req); token=os.getenv('GROWW_ACCESS_TOKEN')
    if not os.getenv('GROWW_OWNER_EMAIL') or u['email']!=os.getenv('GROWW_OWNER_EMAIL','').strip().lower(): fail('Groww preview is restricted to the configured owner account.',403)
    if not token: fail('Set GROWW_ACCESS_TOKEN on your local server first. CSV and manual entry remain available.')
    try:
        request=urllib.request.Request('https://api.groww.in/v1/holdings/user',headers={'Accept':'application/json','Authorization':'Bearer '+token,'X-API-VERSION':'1.0'})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        with urllib.request.build_opener(NoRedirect).open(request,timeout=12) as r:
            raw=r.read(4_000_001)
            if len(raw)>4_000_000:fail('Groww response exceeds size limit',502)
            data=json.loads(raw)
        if data.get('status')!='SUCCESS': fail('Groww did not return successful holdings',502)
        rows=[dict(symbol=h['trading_symbol'],kind='Equity',quantity=h['quantity'],average=h['average_price'],mark=None,multiplier=1,mark_date=None,source='Groww read-only preview') for h in data['payload']['holdings'] if h['quantity']>0]
        return rows
    except HTTPException: raise
    except Exception: fail('Groww connection failed. Check token, account entitlement and internet access.',502)
class Watch(BaseModel): symbol:str;kind:str='Equity'
@app.get('/api/watchlist')
def watch(req:Request):
    with db() as c:return [dict(r) for r in c.execute('SELECT symbol,kind FROM watchlist WHERE user_id=? ORDER BY symbol',(user(req)['id'],))]
@app.post('/api/watchlist')
def watch_add(p:Watch,req:Request):
    with db() as c:c.execute('INSERT OR IGNORE INTO watchlist VALUES(?,?,?)',(user(req)['id'],sym(p.symbol),kind(p.kind)))
    return {'ok':True}
@app.delete('/api/watchlist')
def watch_delete(p:Watch,req:Request):
    with db() as c:c.execute('DELETE FROM watchlist WHERE user_id=? AND symbol=? AND kind=?',(user(req)['id'],sym(p.symbol),kind(p.kind)))
    return {'ok':True}
class DataImport(BaseModel):symbol:str;source:str;csv:str;kind:str='Equity'
@app.post('/api/data')
def data_import(p:DataImport,req:Request):
    uid=user(req)['id'];s=sym(p.symbol);source=p.source.strip()[:120]; k=kind(p.kind)
    if not source: fail('Data provenance is required')
    reader=csv.DictReader(io.StringIO(p.csv.lstrip('\ufeff'))); required={'date','open','high','low','close','volume'}
    if not reader.fieldnames or not required.issubset(reader.fieldnames): fail('CSV must contain date,open,high,low,close,volume')
    rows=[]; seen=set()
    for r in reader:
        dt=day(r['date']); o,h,l,cl=[num(r[k],.000001) for k in ['open','high','low','close']]; v=num(r['volume'])
        if l>min(o,cl) or h<max(o,cl) or l>h or dt in seen: fail(f'Invalid OHLC or duplicate date: {dt}')
        seen.add(dt);rows.append((uid,s,dt,o,h,l,cl,v,source))
        if len(rows)>10000: fail('Max 10,000 daily observations')
    if not rows: fail('CSV is empty')
    # Replace a symbol atomically to prevent mixing adjusted/unadjusted providers.
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT provider,kind FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
        if old and (old['provider']=='upstox' or old['kind']!=k): fail('Use a new alias for a different provider or asset class.',409)
        c.execute('DELETE FROM candles WHERE user_id=? AND symbol=?',(uid,s)); c.executemany('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)',rows)
        c.execute("INSERT OR REPLACE INTO dataset_meta VALUES(?,?,?,'csv',NULL,NULL,datetime('now'))",(uid,s,k))
    return {'count':len(rows)}
@app.get('/api/data')
def datasets(req:Request):
    with db() as c:return [dict(r) for r in c.execute("SELECT candles.symbol,candles.source,count(*) count,min(date) first,max(date) last,COALESCE(dataset_meta.kind,'Unclassified') kind FROM candles LEFT JOIN dataset_meta ON dataset_meta.user_id=candles.user_id AND dataset_meta.symbol=candles.symbol WHERE candles.user_id=? GROUP BY candles.symbol,candles.source,dataset_meta.kind ORDER BY candles.symbol",(user(req)['id'],))]
class Research(BaseModel):symbol:str;horizon:int=5;cost_bps:float=25
@app.post('/api/research')
def research(p:Research,req:Request):
    return v2_run(user(req)['id'],sym(p.symbol),p.horizon,p.cost_bps)
@app.get('/api/runs')
def runs(req:Request):
    with db() as c: return [dict(id=r['id'],created=r['created'],**json.loads(r['result'])) for r in c.execute('SELECT * FROM runs WHERE user_id=? ORDER BY id DESC LIMIT 30',(user(req)['id'],))]
class Profile(BaseModel):goal:str='Long-term + swing';risk:str='Moderate'
@app.get('/api/profile')
def profile(req:Request):
    with db() as c:r=c.execute('SELECT goal,risk FROM profile WHERE user_id=?',(user(req)['id'],)).fetchone()
    return dict(r) if r else Profile().model_dump()
@app.put('/api/profile')
def profile_set(p:Profile,req:Request):
    if p.goal not in ['Long-term + swing','Long-term','Swing'] or p.risk not in ['Conservative','Moderate','Aggressive']: fail('Invalid profile')
    with db() as c:c.execute('INSERT OR REPLACE INTO profile VALUES(?,?,?)',(user(req)['id'],p.goal,p.risk))
    return {'ok':True}
from v2 import register
v2_run=register(app,db,user,fail,sym,kind,num,day)
from agents import register_v3
agent_service=register_v3(app,db,user,fail,sym,v2_run)
from market import register_market
market_service=register_market(app,db,user,fail,sym,kind,v2_run)
from intelligence import register_intelligence
register_intelligence(app,db,user,fail,sym,v2_run)
from accounting import register_accounting
register_accounting(app,db,user,fail,sym,v2_run)
from execution import register_execution
settle_virtual=register_execution(app,db,user,fail,sym)
from alerts import register_alerts
collect_alerts=register_alerts(app,db,user,fail)
from operations import register_operations
operations_service=register_operations(app,db,user,fail,sym,market_service)
from delivery import register_delivery
deliver_alert=register_delivery(app,db,user,fail)
def maintenance():
    operations_service["daily"]();settle_virtual();operations_service["strategy"]();collect_alerts();deliver_alert()
market_service['set_maintenance'](maintenance)
from final_release import register_final
register_final(app,db,user,fail,sym,market_service)
from security import register_security
verify_mfa=register_security(app,db,user,fail,password,login_guard,DB)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/')
def index():return FileResponse(ROOT/'static'/'index.html')
