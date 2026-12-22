"""V7: prospective, next-session virtual fill engine. Never connects to order APIs."""
import math,sqlite3,threading
from datetime import datetime,date,time,timedelta,timezone
from decimal import Decimal, ROUND_HALF_UP
from fastapi import Request
from pydantic import BaseModel,Field
from v2 import fingerprint,synthetic,IST
class VirtualOrder(BaseModel):
    reference:str=Field(min_length=1,max_length=100)
    symbol:str;side:str
    quantity:int=Field(gt=0,le=1000000)
    fee_bps:float=Field(default=25,ge=0,le=500)
    slippage_bps:float=Field(default=10,ge=0,le=500)
    confirmed:bool=False
def now():return datetime.now(timezone.utc)
def paise(x):return int((Decimal(str(x))*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
def register_execution(app,db,user,fail,sym):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS virtual_orders(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),reference TEXT,symbol TEXT,side TEXT,qty INTEGER,fee_bps REAL,slippage_bps REAL,issued TEXT,anchor TEXT,prefix_hash TEXT,status TEXT,reason TEXT,fill_date TEXT,fill_paise INTEGER,fee_paise INTEGER,UNIQUE(user_id,reference));
    ''')
    @app.post('/api/v7/orders')
    def submit(p:VirtualOrder,req:Request):
        uid=user(req)['id'];s=sym(p.symbol);side=p.side.upper();issued=now();today=issued.astimezone(IST).date()
        if not p.confirmed or side not in ('BUY','SELL'):fail('Confirm this is a virtual cash-only BUY or SELL')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            cash=c.execute('SELECT cash_paise FROM paper_cash WHERE user_id=?',(uid,)).fetchone()
            m=c.execute('SELECT kind FROM dataset_meta WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
            if not cash:fail('Initialize paper account in Paper trading first')
            if not m or m['kind'] not in ('Equity','ETF'):fail('Only classified cash equities/ETFs supported')
            rows=[dict(r) for r in c.execute('SELECT date,open,high,low,close,volume,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(uid,s))]
            if not rows or synthetic(rows[-1]['source']) or not 0<(today-date.fromisoformat(rows[-1]['date'])).days<=7:fail('Completed recent non-demo candle required')
            if c.execute("SELECT 1 FROM virtual_orders WHERE user_id=? AND symbol=? AND status='pending'",(uid,s)).fetchone():fail('One pending order per instrument',409)
            if side=='SELL':
                pos=c.execute('SELECT quantity FROM paper_positions WHERE user_id=? AND symbol=?',(uid,s)).fetchone()
                if not pos or p.quantity>pos['quantity']:fail('Insufficient virtual units at submission')
            try:id=c.execute("INSERT INTO virtual_orders(user_id,reference,symbol,side,qty,fee_bps,slippage_bps,issued,anchor,prefix_hash,status) VALUES(?,?,?,?,?,?,?,?,?,?,'pending')",(uid,p.reference,s,side,p.quantity,p.fee_bps,p.slippage_bps,issued.isoformat(),rows[-1]['date'],fingerprint(rows))).lastrowid
            except sqlite3.IntegrityError:fail('Duplicate virtual order reference',409)
        return {'id':id,'status':'pending','note':'Will evaluate first observed post-issue completed daily session, not a live broker fill.'}
    def settle(uid=None):
        stats={'filled':0,'rejected':0,'pending':0}
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            query="SELECT * FROM virtual_orders WHERE status='pending'";params=[]
            if uid is not None:query+=' AND user_id=?';params=[uid]
            for row in c.execute(query+' ORDER BY id',params).fetchall():
                r=dict(row);t=now();issued=datetime.fromisoformat(r['issued']);today=t.astimezone(IST).date()
                rows=[dict(x) for x in c.execute('SELECT date,open,high,low,close,volume,source FROM candles WHERE user_id=? AND symbol=? ORDER BY date',(r['user_id'],r['symbol']))]
                prefix=[x for x in rows if x['date']<=r['anchor']]
                def reject(msg):
                    c.execute("UPDATE virtual_orders SET status='rejected',reason=? WHERE id=? AND status='pending'",(msg,r['id']));stats['rejected']+=1
                if not prefix or fingerprint(prefix)!=r['prefix_hash']:reject('Historical input revised or missing');continue
                after=[x for x in rows if x['date']>r['anchor'] and date.fromisoformat(x['date'])<today and datetime.combine(date.fromisoformat(x['date']),time(9,15),IST)>issued]
                if not after:
                    if (t-issued).days>10:reject('No completed post-issue observation within deadline')
                    else:stats['pending']+=1
                    continue
                bar=after[0]
                if (date.fromisoformat(bar['date'])-issued.astimezone(IST).date()).days>10:reject('First eligible observation too late');continue
                if synthetic(bar['source']) or r['qty']>bar['volume']*.01:reject('Source or conservative volume cap failed');continue
                direction=1 if r['side']=='BUY' else -1;price=paise(bar['open']*(1+direction*r['slippage_bps']/10000))
                if price<=0:reject('Invalid fill price');continue
                total=price*r['qty'];fee=int((Decimal(total)*Decimal(str(r['fee_bps']))/10000).quantize(Decimal(1),rounding=ROUND_HALF_UP))
                cash=c.execute('SELECT cash_paise FROM paper_cash WHERE user_id=?',(r['user_id'],)).fetchone()
                pos=c.execute('SELECT quantity,cost_paise FROM paper_positions WHERE user_id=? AND symbol=?',(r['user_id'],r['symbol'])).fetchone()
                q,basis=(pos['quantity'],pos['cost_paise']) if pos else (0,0);bal=cash['cash_paise'] if cash else 0;realized=0
                if r['side']=='BUY':
                    if total+fee>bal:reject('Insufficient virtual cash at fill');continue
                    bal-=total+fee;q+=r['qty'];basis+=total+fee
                else:
                    if r['qty']>q:reject('Insufficient virtual units at fill');continue
                    disposed=int((Decimal(basis)*r['qty']/q).quantize(Decimal(1),rounding=ROUND_HALF_UP));q-=r['qty'];basis-=disposed;bal+=total-fee;realized=total-fee-disposed
                c.execute('UPDATE paper_cash SET cash_paise=? WHERE user_id=?',(bal,r['user_id']))
                if q:c.execute('INSERT OR REPLACE INTO paper_positions VALUES(?,?,?,?)',(r['user_id'],r['symbol'],q,basis))
                else:c.execute('DELETE FROM paper_positions WHERE user_id=? AND symbol=?',(r['user_id'],r['symbol']))
                c.execute('INSERT INTO paper_trades(user_id,symbol,side,qty,price_paise,fee_paise,created,realized_paise) VALUES(?,?,?,?,?,?,?,?)',(r['user_id'],r['symbol'],r['side'],r['qty'],price,fee,t.isoformat(),realized))
                c.execute("UPDATE virtual_orders SET status='filled',reason='Simulated next observed session open plus slippage',fill_date=?,fill_paise=?,fee_paise=? WHERE id=?",(bar['date'],price,fee,r['id']));stats['filled']+=1
        return stats
    @app.get('/api/v7/orders')
    def orders(req:Request):
        with db() as c:return [dict(r) for r in c.execute('SELECT id,reference,symbol,side,qty,issued,anchor,status,reason,fill_date,fill_paise,fee_paise FROM virtual_orders WHERE user_id=? ORDER BY id DESC LIMIT 500',(user(req)['id'],))]
    @app.post('/api/v7/settle')
    def manual(req:Request):return settle(user(req)['id'])
    @app.delete('/api/v7/orders/{id}')
    def cancel(id:int,req:Request):
        with db() as c:
            if not c.execute("UPDATE virtual_orders SET status='cancelled',reason='User cancelled' WHERE user_id=? AND id=? AND status='pending'",(user(req)['id'],id)).rowcount:fail('Pending order not found',404)
        return {'ok':True}
    return settle
