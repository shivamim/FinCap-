"""Optional owner-only generic Telegram notifications. No financial or provider data sent."""
import json, os, re, urllib.request
from datetime import datetime, timezone
from fastapi import Request
from pydantic import BaseModel
class Toggle(BaseModel):
    enabled:bool=False
    confirmed:bool=False
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
def credentials(email):
    token=os.getenv('FINCAP_TELEGRAM_BOT_TOKEN','')
    chat=os.getenv('FINCAP_TELEGRAM_CHAT_ID','')
    if email==os.getenv('FINCAP_TELEGRAM_OWNER_EMAIL','').strip().lower() and re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{20,100}',token) and re.fullmatch(r'-?[0-9]{1,20}',chat):return token,chat
def send(token,chat):
    # Explicit opt-in: a generic signal only. No symbols, holdings, prices, names or IDs.
    payload=json.dumps({'chat_id':chat,'text':'FinCap has a new workspace notification. Sign in privately to review it.'}).encode()
    req=urllib.request.Request('https://api.telegram.org/bot'+token+'/sendMessage',data=payload,headers={'Content-Type':'application/json'},method='POST')
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=5) as res:
        return bool(json.loads(res.read(65536)).get('ok'))
def register_delivery(app,db,user,fail):
    with db() as c:c.executescript('''
    CREATE TABLE IF NOT EXISTS notification_policy(user_id INTEGER PRIMARY KEY REFERENCES users(id),enabled INTEGER NOT NULL,after_id INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS notification_delivery(user_id INTEGER REFERENCES users(id),inbox_id INTEGER REFERENCES inbox(id),status TEXT NOT NULL,created TEXT NOT NULL,PRIMARY KEY(user_id,inbox_id));
    ''')
    @app.get('/api/v9/delivery')
    def status(req:Request):
        u=user(req)
        with db() as c:
            p=c.execute('SELECT enabled FROM notification_policy WHERE user_id=?',(u['id'],)).fetchone()
            counts={r[0]:r[1] for r in c.execute('SELECT status,count(*) FROM notification_delivery WHERE user_id=? GROUP BY status',(u['id'],))}
        return {'configured':bool(credentials(u['email'])),'enabled':bool(p and p[0]),'counts':counts}
    @app.put('/api/v9/delivery')
    def toggle(p:Toggle,req:Request):
        u=user(req)
        if p.enabled and (not p.confirmed or not credentials(u['email'])):fail('Confirm generic external notifications and configure owner-only Telegram credentials')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT enabled FROM notification_policy WHERE user_id=?',(u['id'],)).fetchone()
            if old and bool(old[0])==p.enabled:return {'ok':True}
            latest=c.execute('SELECT coalesce(max(id),0) FROM inbox WHERE user_id=?',(u['id'],)).fetchone()[0]
            c.execute('INSERT OR REPLACE INTO notification_policy VALUES(?,?,?)',(u['id'],int(p.enabled),latest))
        return {'ok':True}
    def deliver():
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for r in c.execute('''SELECT p.user_id,u.email,i.id FROM notification_policy p JOIN users u ON u.id=p.user_id JOIN inbox i ON i.user_id=p.user_id AND i.id>p.after_id LEFT JOIN notification_delivery d ON d.user_id=p.user_id AND d.inbox_id=i.id WHERE p.enabled=1 AND d.inbox_id IS NULL ORDER BY i.id LIMIT 20''').fetchall():
                config=credentials(r['email'])
                if not config:continue
                # Claim before sending. Unknown delivery is never retried automatically.
                uid,iid=r['user_id'],r['id']
                c.execute('INSERT INTO notification_delivery VALUES(?,?,?,?)',(uid,iid,'attempted',datetime.now(timezone.utc).isoformat()))
                break
            else:return
        try:result='sent' if send(*config) else 'failed'
        except Exception:result='unknown'
        with db() as c:c.execute('UPDATE notification_delivery SET status=? WHERE user_id=? AND inbox_id=?',(result,uid,iid))
    return deliver
