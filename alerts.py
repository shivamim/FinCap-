"""V7–V8 local durable notification inbox. No external messages or secrets."""
from datetime import datetime,timezone
from fastapi import Request
def register_alerts(app,db,user,fail):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS inbox(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),event_key TEXT,title TEXT,message TEXT,created TEXT,seen INTEGER DEFAULT 0,UNIQUE(user_id,event_key));
    ''')
    def collect():
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for tab,state,name,detail in [('agent_jobs',('completed','failed','cancelled'),'Research job','stage'),('refresh_tasks',('completed','failed'),'Data refresh','symbol'),('virtual_orders',('filled','rejected','cancelled'),'Virtual order','symbol'),('strategy_orders',('filled','rejected','cancelled'),'Strategy simulation','symbol')]:
                marks=','.join('?' for _ in state)
                # tab and column names are fixed constants, never user input.
                rows=c.execute(f'SELECT id,user_id,status,{detail} detail FROM {tab} WHERE status IN ({marks})',state)
                for r in rows:
                    event=f'{tab}:{r["id"]}:{r["status"]}'
                    c.execute('INSERT OR IGNORE INTO inbox(user_id,event_key,title,message,created) VALUES(?,?,?,?,?)',(r['user_id'],event,name+' '+r['status'],str(r['detail'] or '#'+str(r['id']))+' · #'+str(r['id']),datetime.now(timezone.utc).isoformat()))
    @app.get('/api/v8/alerts')
    def alerts(req:Request):
        uid=user(req)['id']
        with db() as c:return [dict(r) for r in c.execute('SELECT id,title,message,created,seen FROM inbox WHERE user_id=? ORDER BY id DESC LIMIT 200',(uid,))]
    @app.post('/api/v8/alerts/read')
    def read(req:Request):
        uid=user(req)['id']
        with db() as c:c.execute('UPDATE inbox SET seen=1 WHERE user_id=?',(uid,))
        return {'ok':True}
    return collect
