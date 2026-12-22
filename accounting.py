"""V6: user-recorded cash/asset ledger, FIFO basis, reconciliation and scenario risk."""
import math,json,sqlite3
from decimal import Decimal,ROUND_HALF_UP
from datetime import date
from fastapi import Request
from pydantic import BaseModel,Field
from v2 import ist_today,synthetic
class LedgerEvent(BaseModel):
    external_id:str=Field(min_length=1,max_length=100)
    date:str;type:str;symbol:str|None=None
    quantity:float=Field(default=0,ge=0,le=1e8)
    price:float=Field(default=0,ge=0,le=1e9)
    amount:float=Field(default=0,ge=0,le=1e12)
    fee:float=Field(default=0,ge=0,le=1e8)
class Stress(BaseModel):shock:float=Field(ge=-1,le=1)
def D(x):return Decimal(str(x))
def cents(x):return int((D(x)*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
def replay(events):
    cash=0;lots={};realized=0;dividends=0;flows=[];detail=[]
    for e in events:
        typ=e['type'];s=e['symbol'];q=D(e['quantity']);price=D(e['price']);fee=e['fee_paise'];amount=e['amount_paise'];pnl=0
        if typ=='DEPOSIT':cash+=amount;flows.append((e['date'],-amount/100))
        elif typ=='WITHDRAWAL':cash-=amount;flows.append((e['date'],amount/100))
        elif typ=='DIVIDEND':cash+=amount;dividends+=amount
        elif typ=='BUY':
            total=cents(q*price)+fee;cash-=total;lots.setdefault(s,[]).append([q,total])
        elif typ=='SELL':
            remain=q;basis=0;available=sum((x[0] for x in lots.get(s,[])),D(0))
            if remain>available:raise ValueError('Sell exceeds recorded FIFO units: '+s)
            while remain>0:
                lot=lots[s][0];take=min(remain,lot[0]);part=lot[1] if take==lot[0] else int((D(lot[1])*take/lot[0]).quantize(D(1),rounding=ROUND_HALF_UP))
                basis+=part;lot[0]-=take;lot[1]-=part;remain-=take
                if lot[0]==0:lots[s].pop(0)
            net=cents(q*price)-fee;cash+=net;pnl=net-basis;realized+=pnl
        elif typ=='FEE':cash-=amount
        if cash<0:raise ValueError('Recorded cash would become negative on '+e['date']+'; enter funding first.')
        detail.append({'external_id':e['external_id'],'realized':pnl/100,'cash_after':cash/100})
    positions=[{'symbol':s,'quantity':float(sum(x[0] for x in l)),'cost':sum(x[1] for x in l)/100} for s,l in lots.items() if l]
    return {'cash':cash/100,'realized':realized/100,'dividends':dividends/100,'positions':positions,'flows':flows,'detail':detail}
def xirr(flows):
    if len(flows)<2:return None
    base=date.fromisoformat(flows[0][0]);pairs=[((date.fromisoformat(d)-base).days/365,a) for d,a in flows]
    if not any(x>0 for _,x in pairs) or not any(x<0 for _,x in pairs) or pairs[-1][0]<=0:return None
    def npv(r):return sum(a/(1+r)**t for t,a in pairs)
    # Multiple roots possible: report only when the sampled domain brackets exactly one.
    grid=[-.99,-.95,-.9,-.75,-.5,-.25,0,.1,.25,.5,1,2,5,10,20,50,100];brackets=[]
    for a,b in zip(grid,grid[1:]):
        if npv(a)*npv(b)<0:brackets.append((a,b))
    exact=[r for r in grid if abs(npv(r))<1e-7]
    if exact:return exact[0] if len(exact)==1 and not brackets else None
    if len(brackets)!=1:return None
    lo,hi=brackets[0]
    for _ in range(80):
        mid=(lo+hi)/2
        if npv(lo)*npv(mid)<=0:hi=mid
        else:lo=mid
    return (lo+hi)/2
def register_accounting(app,db,user,fail,sym,v2):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS investment_events(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),external_id TEXT,date TEXT,type TEXT,symbol TEXT,quantity TEXT,price TEXT,amount_paise INTEGER,fee_paise INTEGER,UNIQUE(user_id,external_id));
    ''')
    def events(c,uid):return [dict(r) for r in c.execute('SELECT * FROM investment_events WHERE user_id=? ORDER BY date,id',(uid,))]
    @app.post('/api/v6/ledger')
    def record(p:LedgerEvent,req:Request):
        uid=user(req)['id'];typ=p.type.upper()
        try:dt=date.fromisoformat(p.date)
        except ValueError:fail('Invalid date')
        if dt>ist_today() or typ not in ('DEPOSIT','WITHDRAWAL','BUY','SELL','DIVIDEND','FEE'):fail('Invalid event type or date')
        s=sym(p.symbol) if p.symbol else None
        if typ in ('BUY','SELL'):
            if not s or p.quantity<=0 or p.price<=0 or p.amount!=0:fail('Trade requires symbol, positive quantity/price and no separate cash amount')
            _,m=v2.get_rows(uid,s)
            if not m or m['kind'] not in ('Equity','ETF','Mutual Fund'):fail('Classify asset as equity, ETF or mutual fund first. No leveraged accounting.')
        elif p.amount<=0 or p.quantity or p.price or p.fee:fail('Cash flow requires positive amount and zero trade fields')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            try:c.execute('INSERT INTO investment_events(user_id,external_id,date,type,symbol,quantity,price,amount_paise,fee_paise) VALUES(?,?,?,?,?,?,?,?,?)',(uid,p.external_id,dt.isoformat(),typ,s,str(p.quantity),str(p.price),cents(p.amount),cents(p.fee)))
            except sqlite3.IntegrityError:fail('Duplicate transaction reference',409)
            try:replay(events(c,uid))
            except ValueError as e:fail(str(e))
        return {'ok':True}
    @app.get('/api/v6/ledger')
    def ledger(req:Request):
        uid=user(req)['id']
        with db() as c:ev=events(c,uid); holdings=[dict(r) for r in c.execute('SELECT symbol,quantity,multiplier FROM holdings WHERE user_id=? AND kind IN (\'Equity\',\'ETF\',\'Mutual Fund\')',(uid,))]
        state=replay(ev);marks=0;missing=[];summary={}
        for p in state['positions']:
            rows,m=v2.get_rows(uid,p['symbol']);r=rows[-1] if rows else None
            usable=r and not synthetic(r['source']) and 0<=(ist_today()-date.fromisoformat(r['date'])).days<=7
            p['mark']=r['close'] if usable else None;p['mark_date']=r['date'] if usable else None;p['value']=p['quantity']*p['mark'] if usable else None;p['unrealized']=p['value']-p['cost'] if usable else None
            if usable:marks+=p['value']
            else:missing.append(p['symbol'])
            summary[p['symbol']]=p['quantity']
        snapshots={}
        for h in holdings:snapshots[h['symbol']]=snapshots.get(h['symbol'],0)+h['quantity']*h['multiplier']
        state['reconcile']=[{'symbol':s,'ledger_units':summary.get(s,0),'snapshot_units':snapshots.get(s,0),'difference':summary.get(s,0)-snapshots.get(s,0)} for s in sorted(set(summary)|set(snapshots))]
        state['marked_assets']=marks;state['missing_marks']=missing;state['equity']=state['cash']+marks if not missing else None
        state['xirr']=xirr(state['flows']+[(ist_today().isoformat(),state['equity'])]) if state['equity'] is not None and state['flows'] else None
        state['events']=[{k:r[k] for k in ('external_id','date','type','symbol','quantity','price','amount_paise','fee_paise')} for r in ev[-500:]]
        state['note']='Separate user-recorded ledger, not broker-certified transaction history. FIFO estimates not tax advice; no corporate-action corrections, taxes or margin. XIRR is withheld when marks missing.'
        return state
    @app.post('/api/v6/stress')
    def stress(p:Stress,req:Request):
        state=ledger(req)
        if state['equity'] is None:fail('Complete non-stale marks required')
        return {'before':state['equity'],'after':state['cash']+state['marked_assets']*(1+p.shock),'change':state['marked_assets']*p.shock,'note':'Uniform cash-asset price shock only; no probability, liquidity, derivatives or sector differentiation.'}
