"""V9: bounded daily data maintenance and isolated, opt-in paper strategy."""
import json, math
from datetime import datetime, date, time, timedelta, timezone
from fastapi import Request
from pydantic import BaseModel, Field
from v2 import IST, fingerprint, synthetic
from execution import paise
from critical_agents import POLICY_VERSION

def now(): return datetime.now(timezone.utc)
def bars(c,uid,s):
    return [dict(r) for r in c.execute('SELECT date,open,high,low,close,volume,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(uid,s))]
class DataPolicy(BaseModel):
    enabled:bool=False
    symbols:list[str]=Field(default_factory=list,max_length=30)
class StrategyPolicy(BaseModel):
    enabled:bool=False
    capital:int=Field(default=100000,ge=1000,le=10000000)
    max_positions:int=Field(default=3,ge=1,le=5)
    allocation_pct:int=Field(default=5,ge=1,le=10)
    min_score:float=Field(default=.65,ge=.60,le=.95)
    confirmed:bool=False

def register_operations(app,db,user,fail,sym,market):
    with db() as c:c.executescript('''
    CREATE TABLE IF NOT EXISTS data_policy(user_id INTEGER PRIMARY KEY REFERENCES users(id),enabled INTEGER NOT NULL,symbols TEXT NOT NULL,last_day TEXT,last_status TEXT);
    CREATE TABLE IF NOT EXISTS strategy_policy(user_id INTEGER PRIMARY KEY REFERENCES users(id),enabled INTEGER NOT NULL,capital INTEGER NOT NULL,cash INTEGER NOT NULL,max_positions INTEGER NOT NULL,allocation_pct INTEGER NOT NULL,min_score REAL NOT NULL,activated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS strategy_orders(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),symbol TEXT,side TEXT,job_id INTEGER,issued TEXT,anchor TEXT,prefix_hash TEXT,qty INTEGER,budget INTEGER,horizon INTEGER,status TEXT,reason TEXT,fill_date TEXT,price INTEGER,fee INTEGER);
    CREATE TABLE IF NOT EXISTS strategy_positions(user_id INTEGER REFERENCES users(id),symbol TEXT,qty INTEGER,cost INTEGER,entry_date TEXT,horizon INTEGER,entry_order INTEGER,PRIMARY KEY(user_id,symbol));
    CREATE TABLE IF NOT EXISTS strategy_review(user_id INTEGER REFERENCES users(id),job_id INTEGER,symbol TEXT,reason TEXT,PRIMARY KEY(user_id,job_id,symbol));
    CREATE INDEX IF NOT EXISTS strategy_pending ON strategy_orders(status,user_id);
    ''')
    @app.get('/api/v9/maintenance')
    def data_status(req:Request):
        uid=user(req)['id']
        with db() as c:
            p=c.execute('SELECT * FROM data_policy WHERE user_id=?',(uid,)).fetchone()
            linked=[r[0] for r in c.execute("SELECT symbol FROM dataset_meta WHERE user_id=? AND provider='upstox' ORDER BY symbol",(uid,))]
        return {'enabled':bool(p and p['enabled']),'symbols':json.loads(p['symbols']) if p else [],'last_day':p['last_day'] if p else None,'last_status':p['last_status'] if p else None,'linked':linked,'provider_ready':bool(market['owner'](uid))}
    @app.put('/api/v9/maintenance')
    def configure_data(p:DataPolicy,req:Request):
        uid=user(req)['id'];symbols=list(dict.fromkeys(sym(s) for s in p.symbols))
        if p.enabled and (not symbols or not market['owner'](uid)):fail('Select linked provider datasets and configure the private token')
        with db() as c:
            for s in symbols:
                if not c.execute("SELECT 1 FROM dataset_meta WHERE user_id=? AND symbol=? AND provider='upstox'",(uid,s)).fetchone():fail('Not a linked Upstox dataset: '+s)
            c.execute('INSERT INTO data_policy VALUES(?,?,?,NULL,NULL) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,symbols=excluded.symbols',(uid,int(p.enabled),json.dumps(symbols)))
        return {'ok':True}
    def daily():
        t=now().astimezone(IST);day=t.date().isoformat()
        # Prior completed session only; run once after 08:00 IST, weekends included.
        if t.hour<8:return
        with db() as c: configs=[dict(r) for r in c.execute('SELECT * FROM data_policy WHERE enabled=1 AND (last_day IS NULL OR last_day<>?)',(day,))]
        for p in configs:
            uid=p['user_id'];ready=bool(market['owner'](uid))
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                if not c.execute('UPDATE data_policy SET last_day=?,last_status=? WHERE user_id=? AND enabled=1 AND (last_day IS NULL OR last_day<>?)',(day,'Queuing' if ready else 'Provider unavailable',uid,day)).rowcount:continue
                if not ready:continue
                count=0
                for s in json.loads(p['symbols']):
                    m=c.execute("SELECT * FROM dataset_meta WHERE user_id=? AND symbol=? AND provider='upstox'",(uid,s)).fetchone()
                    if not m or c.execute("SELECT 1 FROM refresh_tasks WHERE user_id=? AND symbol=? AND status IN ('queued','running')",(uid,s)).fetchone():continue
                    stamp=now().isoformat()
                    c.execute("INSERT INTO refresh_tasks(user_id,symbol,key,kind,start,status,created,updated) VALUES(?,?,?,?,?,'queued',?,?)",(uid,s,m['instrument_key'],m['kind'],m['start'],stamp,stamp));count+=1
                c.execute('UPDATE data_policy SET last_status=? WHERE user_id=?',(f'{count} historical refresh(es) queued; inspect market terminal',uid))
    @app.get('/api/v9/strategy')
    def strategy_status(req:Request):
        uid=user(req)['id']
        with db() as c:
            p=c.execute('SELECT * FROM strategy_policy WHERE user_id=?',(uid,)).fetchone()
            return {'policy':dict(p) if p else None,'positions':[dict(r) for r in c.execute('SELECT * FROM strategy_positions WHERE user_id=?',(uid,))],'orders':[dict(r) for r in c.execute('SELECT id,symbol,side,qty,status,reason,issued,fill_date,price,fee FROM strategy_orders WHERE user_id=? ORDER BY id DESC LIMIT 100',(uid,))],'reviews':[dict(r) for r in c.execute('SELECT job_id,symbol,reason FROM strategy_review WHERE user_id=? ORDER BY job_id DESC LIMIT 100',(uid,))]}
    @app.put('/api/v9/strategy')
    def configure_strategy(p:StrategyPolicy,req:Request):
        uid=user(req)['id']
        if p.enabled and not p.confirmed:fail('Confirm isolated virtual simulation')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT * FROM strategy_policy WHERE user_id=?',(uid,)).fetchone()
            if old and p.enabled and p.capital*100!=old['capital']:fail('Starting capital cannot be changed after initialization',409)
            if old:
                stamp=now().isoformat() if p.enabled and not old['enabled'] else old['activated']
                c.execute('UPDATE strategy_policy SET enabled=?,max_positions=?,allocation_pct=?,min_score=?,activated=? WHERE user_id=?',(int(p.enabled),p.max_positions,p.allocation_pct,p.min_score,stamp,uid))
            elif p.enabled:c.execute('INSERT INTO strategy_policy VALUES(?,?,?,?,?,?,?,?)',(uid,1,p.capital*100,p.capital*100,p.max_positions,p.allocation_pct,p.min_score,now().isoformat()))
            if not p.enabled:c.execute("UPDATE strategy_orders SET status='cancelled',reason='Strategy paused' WHERE user_id=? AND status='pending'",(uid,))
        return {'ok':True}
    def queue(c,p,s,rows,side,quantity,budget,horizon,job=None):
        c.execute("INSERT INTO strategy_orders(user_id,symbol,side,job_id,issued,anchor,prefix_hash,qty,budget,horizon,status) VALUES(?,?,?,?,?,?,?,?,?,?,'pending')",(p['user_id'],s,side,job,now().isoformat(),rows[-1]['date'],fingerprint(rows),quantity,budget,horizon))
    def approved_job(c,uid,job_id,s):
        job=c.execute("SELECT result FROM agent_jobs WHERE user_id=? AND id=? AND status='completed'",(uid,job_id)).fetchone()
        if not job:return False
        for item in json.loads(job['result'] or '{}').get('reports',[]):
            if item.get('symbol')!=s:continue
            a=item.get('agents',{});gate=a.get('orchestrator',{});decision=a.get('decision',{}).get('evidence',{})
            return gate.get('status')=='ok' and gate.get('evidence',{}).get('policy_version')==POLICY_VERSION and not gate.get('evidence',{}).get('blockers') and decision.get('status')=='RESEARCH CANDIDATE / HUMAN REVIEW' and not decision.get('blockers')
        return False
    def strategy():
        t=now();today=t.astimezone(IST).date()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            for p0 in c.execute('SELECT * FROM strategy_policy WHERE enabled=1').fetchall():
                p=dict(p0);uid=p['user_id']
                for r in c.execute("SELECT * FROM strategy_orders WHERE user_id=? AND status='pending' ORDER BY id",(uid,)).fetchall():
                    rows=bars(c,uid,r['symbol']);prefix=[b for b in rows if b['date']<=r['anchor']]
                    issued=datetime.fromisoformat(r['issued'])
                    candidates=[b for b in rows if b['date']>r['anchor'] and date.fromisoformat(b['date'])<today and datetime.combine(date.fromisoformat(b['date']),time(9,15),IST)>issued]
                    reason=None
                    if r['side']=='BUY' and not approved_job(c,uid,r['job_id'],r['symbol']):reason='Research job does not pass the current V11 orchestration policy'
                    elif not prefix or fingerprint(prefix)!=r['prefix_hash']:reason='Historical data changed'
                    elif not candidates:
                        if t-issued>timedelta(days=10):reason='No eligible completed session within deadline'
                        else:continue
                    if not reason:
                        b=candidates[0];price=paise(b['open']*(1.001 if r['side']=='BUY' else .999));qty=r['qty'];total=price*qty;fee=(total*25+5000)//10000
                        if synthetic(b['source']) or b['source']!=prefix[-1]['source'] or qty>b['volume']*.01 or price<=0 or date.fromisoformat(b['date'])-issued.astimezone(IST).date()>timedelta(days=10):reason='Source, time or volume check failed'
                        elif r['side']=='BUY':
                            if total+fee>min(p['cash'],r['budget'],p['capital']*p['allocation_pct']//100) or c.execute('SELECT count(*) FROM strategy_positions WHERE user_id=?',(uid,)).fetchone()[0]>=p['max_positions']:reason='Cash, position or allocation cap exceeded at simulated fill'
                            elif c.execute('SELECT 1 FROM strategy_positions WHERE user_id=? AND symbol=?',(uid,r['symbol'])).fetchone():reason='Position already exists'
                            else:
                                p['cash']-=total+fee
                                c.execute('INSERT INTO strategy_positions VALUES(?,?,?,?,?,?,?)',(uid,r['symbol'],qty,total+fee,b['date'],r['horizon'],r['id']))
                        else:
                            pos=c.execute('SELECT * FROM strategy_positions WHERE user_id=? AND symbol=?',(uid,r['symbol'])).fetchone()
                            if not pos or pos['qty']!=qty:reason='Position no longer matches'
                            else:
                                p['cash']+=total-fee;c.execute('DELETE FROM strategy_positions WHERE user_id=? AND symbol=?',(uid,r['symbol']))
                        if not reason:
                            c.execute("UPDATE strategy_orders SET status='filled',reason='Simulated observed post-issue open',fill_date=?,price=?,fee=? WHERE id=?",(b['date'],price,fee,r['id']))
                            c.execute('UPDATE strategy_policy SET cash=? WHERE user_id=?',(p['cash'],uid))
                    if reason:c.execute("UPDATE strategy_orders SET status='rejected',reason=? WHERE id=?",(reason,r['id']))
                # Exit only after the observed model horizon, with another prospective order.
                for pos in c.execute('SELECT * FROM strategy_positions WHERE user_id=?',(uid,)).fetchall():
                    s=pos['symbol'];rows=bars(c,uid,s)
                    if rows and not synthetic(rows[-1]['source']) and 0<(today-date.fromisoformat(rows[-1]['date'])).days<=7 and sum(pos['entry_date']<b['date']<today.isoformat() for b in rows)>=pos['horizon'] and not c.execute("SELECT 1 FROM strategy_orders WHERE user_id=? AND symbol=? AND (status='pending' OR (side='SELL' AND anchor=?))",(uid,s,rows[-1]['date'])).fetchone():
                        queue(c,p,s,rows,'SELL',pos['qty'],0,pos['horizon'])
                # Only fresh completed jobs created after opt-in; review every report once.
                cutoff=max(p['activated'],(t-timedelta(days=2)).isoformat())
                for job in c.execute("SELECT id,result,finished FROM agent_jobs WHERE user_id=? AND status='completed' AND created>=? AND finished>=? ORDER BY id DESC LIMIT 100",(uid,p['activated'],cutoff)).fetchall():
                    for report in json.loads(job['result'] or '{}').get('reports',[]):
                        s=report['symbol']
                        if c.execute('SELECT 1 FROM strategy_review WHERE user_id=? AND job_id=? AND symbol=?',(uid,job['id'],s)).fetchone():continue
                        a=report['agents'];d=a['decision']['evidence'];m=a['prediction']['evidence'];data=a['data']['evidence'];rows=bars(c,uid,s)
                        reason='Research gates not met'
                        if a.get('orchestrator',{}).get('status')=='ok' and a.get('orchestrator',{}).get('evidence',{}).get('policy_version')==POLICY_VERSION and not a['orchestrator']['evidence'].get('blockers') and d.get('status')=='RESEARCH CANDIDATE / HUMAN REVIEW' and not d.get('blockers') and m.get('eligible') and m.get('signal')=='POSITIVE RESEARCH CANDIDATE' and m.get('score',0)>=p['min_score'] and a['data']['status']=='ok' and data.get('kind') in ('Equity','ETF') and rows and c.execute("SELECT 1 FROM dataset_meta WHERE user_id=? AND symbol=? AND provider='upstox' AND kind IN ('Equity','ETF')",(uid,s)).fetchone() and rows[-1]['source'].startswith('Upstox V3 daily / ') and not synthetic(rows[-1]['source']) and 0<(today-date.fromisoformat(rows[-1]['date'])).days<=7 and rows[-1]['date']==m.get('as_of'):
                            prediction=c.execute('SELECT prefix_hash FROM predictions WHERE user_id=? AND symbol=? AND anchor=? AND horizon=? AND score=? AND version=? AND issued<=? ORDER BY id DESC LIMIT 1',(uid,s,m['as_of'],m['horizon'],m['score'],m.get('version'),job['finished'])).fetchone()
                            slots=c.execute('SELECT count(*) FROM strategy_positions WHERE user_id=?',(uid,)).fetchone()[0]+c.execute("SELECT count(*) FROM strategy_orders WHERE user_id=? AND side='BUY' AND status='pending'",(uid,)).fetchone()[0]
                            reserved=c.execute("SELECT coalesce(sum(budget),0) FROM strategy_orders WHERE user_id=? AND side='BUY' AND status='pending'",(uid,)).fetchone()[0]
                            budget=min(p['capital']*p['allocation_pct']//100,p['cash']-reserved)
                            qty=math.floor(budget/(rows[-1]['close']*100*1.02))
                            if not prediction or prediction['prefix_hash']!=fingerprint(rows):reason='Forecast history no longer matches'
                            elif slots>=p['max_positions'] or qty<1 or c.execute("SELECT 1 FROM strategy_orders WHERE user_id=? AND symbol=? AND anchor=? AND side='BUY'",(uid,s,m['as_of'])).fetchone() or c.execute('SELECT 1 FROM strategy_positions WHERE user_id=? AND symbol=?',(uid,s)).fetchone() or c.execute("SELECT 1 FROM strategy_orders WHERE user_id=? AND symbol=? AND status='pending'",(uid,s)).fetchone():reason='Portfolio capacity, cash or duplicate gate'
                            else:
                                queue(c,p,s,rows,'BUY',qty,budget,m['horizon'],job['id']);reason='Virtual entry queued'
                        c.execute('INSERT INTO strategy_review VALUES(?,?,?,?)',(uid,job['id'],s,reason))
    return {'daily':daily,'strategy':strategy}
