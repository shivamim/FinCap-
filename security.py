"""V8: private deployment controls, MFA and operational health; no broker writes."""
import base64, hashlib,hmac,struct,secrets,time,os,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from fastapi import Request
from pydantic import BaseModel
def totp(secret,counter):
    k=base64.b32decode(secret+'='*((8-len(secret)%8)%8));d=hmac.new(k,struct.pack('>Q',counter),hashlib.sha1).digest();o=d[-1]&15
    return str((struct.unpack('>I',d[o:o+4])[0]&0x7fffffff)%1000000).zfill(6)
def match_counter(secret,code,last=-1,now=None):
    if not isinstance(code,str) or len(code)!=6 or not code.isdigit():return None
    step=int(time.time() if now is None else now)//30
    for counter in (step-1,step,step+1):
        if counter>last and hmac.compare_digest(totp(secret,counter),code):return counter
    return None
class Reauth(BaseModel):password:str;code:str=''
class Change(BaseModel):password:str;new_password:str;code:str=''
def register_security(app,db,user,fail,password,login_guard,db_path):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS mfa(user_id INTEGER PRIMARY KEY REFERENCES users(id),secret TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 0,last_counter INTEGER NOT NULL DEFAULT -1);
      CREATE TABLE IF NOT EXISTS security_events(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),event TEXT,created TEXT);
      CREATE TABLE IF NOT EXISTS auth_attempts(ip_hash TEXT,at INTEGER);
      CREATE INDEX IF NOT EXISTS auth_attempts_at ON auth_attempts(at);
    ''')
    def audit(c,uid,name):c.execute('INSERT INTO security_events(user_id,event,created) VALUES(?,?,?)',(uid,name,datetime.now(timezone.utc).isoformat()))
    def reauth(c,uid,p):
        if len(p)>128:fail('Invalid password',401)
        r=c.execute('SELECT password FROM users WHERE id=?',(uid,)).fetchone()
        if not r or not hmac.compare_digest(r['password'],password(p,r['password'].split('$')[0])):fail('Invalid password',401)
    def verify_login(uid,code):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');r=c.execute('SELECT * FROM mfa WHERE user_id=? AND enabled=1',(uid,)).fetchone()
            if not r:
                if os.getenv('FINCAP_PRIVATE_MODE')=='1':fail('Private deployment requires enrolled MFA. Use local owner setup.',401)
                return
            counter=match_counter(r['secret'],code,r['last_counter'])
            if counter is None:fail('A valid fresh authenticator code is required',401)
            c.execute('UPDATE mfa SET last_counter=? WHERE user_id=?',(counter,uid))
    @app.get('/healthz')
    def health():return {'status':'ok'}
    @app.get('/readyz')
    def ready():
        try:
            with db() as c:c.execute('SELECT 1').fetchone()
            return {'status':'ready'}
        except Exception:fail('Database unavailable',503)
    @app.get('/api/v8/status')
    def status(req:Request):
        uid=user(req)['id']
        with db() as c:
            m=c.execute('SELECT enabled FROM mfa WHERE user_id=?',(uid,)).fetchone();events=[dict(x) for x in c.execute('SELECT event,created FROM security_events WHERE user_id=? ORDER BY id DESC LIMIT 25',(uid,))]
            jobs=c.execute("SELECT status,count(*) n FROM agent_jobs WHERE user_id=? GROUP BY status",(uid,)).fetchall()
            refresh=c.execute("SELECT status,count(*) n FROM refresh_tasks WHERE user_id=? GROUP BY status",(uid,)).fetchall()
        return {'database':'SQLite','private_mode':os.getenv('FINCAP_PRIVATE_MODE')=='1','https_cookie':os.getenv('FINMATE_HTTPS')=='1','mfa_enabled':bool(m and m['enabled']),'agent_jobs':{r['status']:r['n'] for r in jobs},'refresh_tasks':{r['status']:r['n'] for r in refresh},'events':events,'live_orders':False,'notes':['Application health and configured controls only, not a security certification.','Back up SQLite through the offline management command.']}
    @app.post('/api/v8/mfa/start')
    def mfa_start(p:Reauth,req:Request):
        uid=user(req)['id'];login_guard(req)
        with db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,uid,p.password)
            r=c.execute('SELECT enabled FROM mfa WHERE user_id=?',(uid,)).fetchone()
            if r and r['enabled']:fail('Authenticator already enabled; disable with current code first',409)
            secret=base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')
            c.execute('INSERT OR REPLACE INTO mfa VALUES(?,?,0,-1)',(uid,secret));audit(c,uid,'mfa_setup_started')
        return {'secret':secret,'issuer':'FinCap','note':'Enter this secret manually into a TOTP authenticator, then verify a fresh 6-digit code. Keep it private.'}
    @app.post('/api/v8/mfa/enable')
    def enable(p:Reauth,req:Request):
        uid=user(req)['id'];login_guard(req)
        with db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,uid,p.password);r=c.execute('SELECT * FROM mfa WHERE user_id=? AND enabled=0',(uid,)).fetchone()
            counter=match_counter(r['secret'],p.code) if r else None
            if counter is None:fail('Invalid pending setup or authenticator code',401)
            c.execute('UPDATE mfa SET enabled=1,last_counter=? WHERE user_id=?',(counter,uid));audit(c,uid,'mfa_enabled')
            # Revoke all other sessions. Current session token stays valid.
            digest=hashlib.sha256(req.cookies.get('finmate_session','').encode()).hexdigest()
            c.execute('DELETE FROM sessions WHERE user_id=? AND token<>?',(uid,digest))
        return {'ok':True}
    @app.post('/api/v8/mfa/disable')
    def disable(p:Reauth,req:Request):
        uid=user(req)['id'];login_guard(req)
        if os.getenv('FINCAP_PRIVATE_MODE')=='1':fail('MFA cannot be disabled through the deployed app; use local recovery.',403)
        with db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,uid,p.password);r=c.execute('SELECT * FROM mfa WHERE user_id=? AND enabled=1',(uid,)).fetchone()
            if not r or match_counter(r['secret'],p.code,r['last_counter']) is None:fail('Fresh authenticator code required',401)
            c.execute('DELETE FROM mfa WHERE user_id=?',(uid,));audit(c,uid,'mfa_disabled')
        return {'ok':True}
    @app.post('/api/v8/password')
    def change(p:Change,req:Request):
        uid=user(req)['id'];login_guard(req)
        if not 12<=len(p.new_password)<=128:fail('New password must contain 12–128 characters')
        with db() as c:
            c.execute('BEGIN IMMEDIATE');reauth(c,uid,p.password);r=c.execute('SELECT * FROM mfa WHERE user_id=? AND enabled=1',(uid,)).fetchone()
            if r:
                counter=match_counter(r['secret'],p.code,r['last_counter'])
                if counter is None:fail('Fresh authenticator code required',401)
                c.execute('UPDATE mfa SET last_counter=? WHERE user_id=?',(counter,uid))
            c.execute('UPDATE users SET password=? WHERE id=?',(password(p.new_password),uid));c.execute('DELETE FROM sessions WHERE user_id=?',(uid,));audit(c,uid,'password_changed_sessions_revoked')
        return {'ok':True}
    return verify_login
