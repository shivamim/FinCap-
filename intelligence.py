"""V5–V6: explicit asset analytics, benchmark comparison, valuation and macro context."""
import math, json
import numpy as np
import pandas as pd
from datetime import date,datetime,timezone
from fastapi import Request,HTTPException
from pydantic import BaseModel,Field
from v2 import ist_today,synthetic
from ensemble import ensemble,VERSION
class Compare(BaseModel):symbol:str;benchmark:str;horizon:int=5;cost_bps:float=25
class Option(BaseModel):
    spot:float=Field(gt=0,le=1e9);strike:float=Field(gt=0,le=1e9);days:int=Field(gt=0,le=3650)
    volatility:float=Field(gt=0,le=5);rate:float=Field(ge=-.5,le=1);dividend:float=Field(ge=0,le=.5);side:str='CALL'
class Future(BaseModel):
    spot:float=Field(gt=0,le=1e9);future:float=Field(gt=0,le=1e9);days:int=Field(gt=0,le=3650);lot:int=Field(gt=0,le=1000000)
class DCF(BaseModel):
    fcf:float=Field(gt=0,le=1e15);growth:float=Field(ge=-.9,le=1);discount:float=Field(gt=.001,le=1)
    terminal:float=Field(ge=-.2,le=.30);net_debt:float=Field(ge=-1e15,le=1e15);shares:float=Field(gt=0,le=1e15);years:int=Field(ge=3,le=10)
class Macro(BaseModel):
    series:str;observation_date:str;published_date:str;value:float;unit:str;source:str
class Audit(BaseModel):symbol:str|None=None
class Allocation(BaseModel):symbols:list[str]=Field(min_length=2,max_length=12)
def option_math(p):
    if p.side not in ('CALL','PUT'):raise ValueError('Choose CALL or PUT')
    t=p.days/365;S=p.spot;K=p.strike;r=p.rate;q=p.dividend;v=p.volatility
    d1=(math.log(S/K)+(r-q+v*v/2)*t)/(v*math.sqrt(t));d2=d1-v*math.sqrt(t)
    N=lambda x:(1+math.erf(x/math.sqrt(2)))/2
    pdf=math.exp(-d1*d1/2)/math.sqrt(2*math.pi);sr=math.exp(-q*t);kr=math.exp(-r*t)
    if p.side=='CALL':
        value=S*sr*N(d1)-K*kr*N(d2);delta=sr*N(d1);theta=(-S*sr*pdf*v/(2*math.sqrt(t))-r*K*kr*N(d2)+q*S*sr*N(d1))/365
    else:
        value=K*kr*N(-d2)-S*sr*N(-d1);delta=-sr*N(-d1);theta=(-S*sr*pdf*v/(2*math.sqrt(t))+r*K*kr*N(-d2)-q*S*sr*N(-d1))/365
    return {'model_value':value,'delta':delta,'gamma':sr*pdf/(S*v*math.sqrt(t)),'vega_per_vol_point':S*sr*pdf*math.sqrt(t)/100,'theta_per_calendar_day':theta,'assumptions':'European Black–Scholes with continuous dividend yield, flat volatility/rate. Not market premium, margin, liquidity, American exercise, or a forecast.'}
def dcf_math(p):
    if p.discount<=p.terminal+.005:raise ValueError('Discount must exceed terminal growth by >0.5 percentage points')
    def value(discount,growth):
        cash=[p.fcf*(1+growth)**i for i in range(1,p.years+1)]
        enterprise=sum(x/(1+discount)**i for i,x in enumerate(cash,1))+cash[-1]*(1+p.terminal)/(discount-p.terminal)/(1+discount)**p.years
        return (enterprise-p.net_debt)/p.shares
    return {'base_per_share':value(p.discount,p.growth),'scenarios':[{'discount':round(d,4),'growth':round(g,4),'value_per_share':value(d,g)} for d in [max(p.terminal+.006,p.discount-.02),p.discount,p.discount+.02] for g in [max(-.99,p.growth-.03),p.growth,p.growth+.03]],'note':'User-supplied FCF, net debt, shares and rates must have compatible units; scenario sensitivity, not target price.'}
def benchmark(rows,bench):
    a=pd.DataFrame(rows)[['date','close']].rename(columns={'close':'asset'});b=pd.DataFrame(bench)[['date','close']].rename(columns={'close':'benchmark'})
    merged=a.merge(b,on='date').sort_values('date')
    if len(merged)<30:raise ValueError('Need at least 30 common observations')
    asset=merged.asset.astype(float);base=merged.benchmark.astype(float)
    returns=asset.pct_change().dropna();br=base.pct_change().dropna();ex=returns-br
    eq=asset/asset.iloc[0];be=base/base.iloc[0]
    return {'common_points':len(merged),'start':str(merged.date.iloc[0]),'end':str(merged.date.iloc[-1]),'asset_price_return':float(eq.iloc[-1]-1),'benchmark_price_return':float(be.iloc[-1]-1),'annualized_volatility':float(returns.std()*np.sqrt(252)),'tracking_error':float(ex.std()*np.sqrt(252)),'correlation':float(returns.corr(br)) if returns.std()>0 and br.std()>0 else None,'max_drawdown':float((eq/eq.cummax()-1).min()),'excess_return':float(eq.iloc[-1]-be.iloc[-1]),'note':'Common-date close price series, not necessarily synchronized total returns or executable NAV intervals. Annualization assumes approximately 252 observations/year.'}
def register_intelligence(app,db,user,fail,sym,v2):
    with db() as c:c.executescript('''
      CREATE TABLE IF NOT EXISTS macro_observations(user_id INTEGER REFERENCES users(id),series TEXT,observation_date TEXT,published_date TEXT,value REAL,unit TEXT,source TEXT,PRIMARY KEY(user_id,series,observation_date,published_date));
      CREATE TABLE IF NOT EXISTS model_reviews(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),created TEXT,symbol TEXT,version TEXT,samples INTEGER,metrics TEXT);
    ''')
    @app.post('/api/v5/options')
    def opt(p:Option,req:Request):
        user(req)
        try:return option_math(p)
        except ValueError as e:fail(str(e))
    @app.post('/api/v5/futures')
    def fut(p:Future,req:Request):
        user(req);basis=p.future-p.spot
        return {'basis':basis,'basis_pct':basis/p.spot,'annualized_simple_basis':basis/p.spot*365/p.days,'contract_notional':p.future*p.lot,'one_percent_price_move':p.future*p.lot*.01,'note':'Simple carry scenario, not margin, expected return, or roll-adjusted price.'}
    @app.post('/api/v6/dcf')
    def dcf(p:DCF,req:Request):
        user(req)
        try:return dcf_math(p)
        except ValueError as e:fail(str(e))
    @app.post('/api/v5/compare')
    def comp(p:Compare,req:Request):
        uid=user(req)['id'];s=sym(p.symbol);b=sym(p.benchmark);a,m=v2.get_rows(uid,s);bb,bm=v2.get_rows(uid,b)
        if not a or not bb:fail('Import both series first')
        try:
            out=benchmark(a,bb)
            if m and m['kind'] in ('Equity','ETF','Index'):
                try:out['model']=ensemble(a,p.horizon,p.cost_bps)
                except ValueError as e:out['model_unavailable']=str(e)
                close=np.array([r['close'] for r in a]);op=np.array([r['open'] for r in a]);h=p.horizon
                if h in (1,5,20,60) and len(a)>h*30:
                    rr=np.array([close[i+h]/op[i+1]-1 for i in range(0,len(a)-h,h)])
                    out['observed_return_quantiles']=dict(zip(['p10','median','p90'],[float(x) for x in np.quantile(rr,[.1,.5,.9])]))
                    out['quantile_note']='Unconditional historical non-overlapping horizon returns, not a calibrated forecast interval.'
            out.update(symbol=s,benchmark=b,source=a[-1]['source'],benchmark_source=bb[-1]['source'])
            return out
        except ValueError as e:fail(str(e))
    @app.post('/api/v6/allocation')
    def allocation(p:Allocation,req:Request):
        uid=user(req)['id'];series={};symbols=list(dict.fromkeys(sym(s) for s in p.symbols))
        if len(symbols)<2:fail('Select at least two distinct instruments.')
        for s in symbols:
            rows,m=v2.get_rows(uid,s)
            if not m or m['kind'] not in ('Equity','ETF','Mutual Fund') or len(rows)<121 or synthetic(rows[-1]['source']):fail('Need >=121 non-demo cash-asset observations for each symbol.')
            if not 0<=(ist_today()-date.fromisoformat(rows[-1]['date'])).days<=7:fail('Recent data required for each symbol.')
            series[s]=pd.Series({r['date']:r['close'] for r in rows})
        common=pd.DataFrame(series).dropna().sort_index().tail(121)
        if len(common)<61:fail('Insufficient common observations.')
        ret=common.pct_change().dropna();vol=ret.std()
        if (vol<=0).any():fail('Zero-return variation; cannot compute risk scenario.')
        weights=(1/vol)/(1/vol).sum()
        equal=np.ones(len(symbols))/len(symbols);cov=ret.cov().to_numpy()*252
        corr=ret.corr().fillna(0)
        return {'scenario_weights':{s:float(weights[s]) for s in symbols},'scenario_volatility':float(np.sqrt(weights.to_numpy()@cov@weights.to_numpy())),'equal_weight_volatility':float(np.sqrt(equal@cov@equal)),'correlation':corr.to_dict(),'common_observations':len(ret),'note':'Hypothetical inverse historical-volatility scenario only. No transaction suggestions, constraints, return optimization, leverage or validated future risk.'}
    @app.get('/api/v5/model-audit')
    def audit(req:Request,symbol:str|None=None):
        uid=user(req)['id'];query='SELECT version,score,actual,correct,source FROM predictions WHERE user_id=? AND status=\'resolved\''
        params=[uid]
        if symbol:query+=' AND symbol=?';params.append(sym(symbol))
        with db() as c:rows=[dict(r) for r in c.execute(query+' ORDER BY issued,id',params) if not synthetic(r['source'])]
        grouped={}
        for r in rows:grouped.setdefault(r['version'],[]).append(r)
        results=[]
        for version,items in grouped.items():
            p=np.array([i['score'] for i in items]);y=np.array([i['actual']>0 for i in items]);n=len(items);split=n//2
            brier=float(np.mean((p-y)**2));acc=float(np.mean((p>=.5)==y));drift=float(np.mean((p[split:]-y[split:])**2)-np.mean((p[:split]-y[:split])**2)) if split>=15 else None
            results.append({'version':version,'observations':n,'brier':brier,'accuracy':acc,'brier_change_later_minus_earlier':drift,'review':'NEEDS MORE FORWARD EVIDENCE' if n<60 else 'MANUAL VALIDATION REQUIRED','note':'May include overlapping horizons, correlated symbols and changing regimes. No automatic model promotion.'})
        return {'models':results,'note':'Only resolved post-issue predictions, excludes demo sources. No proof of profitability.'}
    @app.post('/api/v5/model-review')
    def model_review(p:Audit,req:Request):
        uid=user(req)['id'];r=audit(req,p.symbol)
        with db() as c:
            for m in r['models']:c.execute('INSERT INTO model_reviews(user_id,created,symbol,version,samples,metrics) VALUES(?,?,?,?,?,?)',(uid,datetime.now(timezone.utc).isoformat(),p.symbol,m['version'],m['observations'],json.dumps(m)))
        return r
    @app.post('/api/v6/macro')
    def macro_add(p:Macro,req:Request):
        uid=user(req)['id']
        try:obs=date.fromisoformat(p.observation_date);pub=date.fromisoformat(p.published_date)
        except ValueError:fail('Invalid observation/publication date')
        if obs>pub or pub>ist_today() or not math.isfinite(p.value) or not p.series.strip() or not p.source.strip() or not p.unit.strip():fail('Invalid point-in-time observation')
        with db() as c:
            try:c.execute('INSERT INTO macro_observations VALUES(?,?,?,?,?,?,?)',(uid,p.series.strip()[:100],obs.isoformat(),pub.isoformat(),p.value,p.unit[:30],p.source[:200]))
            except Exception:fail('Observation already exists; do not overwrite published history',409)
        return {'ok':True}
    @app.get('/api/v6/macro')
    def macro_get(req:Request,as_of:str|None=None):
        uid=user(req)['id']
        try:d=date.fromisoformat(as_of) if as_of else ist_today()
        except ValueError:fail('Invalid as-of date')
        if d>ist_today():fail('Future as-of date')
        with db() as c:return [dict(r) for r in c.execute('SELECT series,observation_date,published_date,value,unit,source FROM macro_observations WHERE user_id=? AND published_date<=? ORDER BY published_date DESC LIMIT 500',(uid,d.isoformat()))]
    @app.get('/api/v6/sectors')
    def sectors(req:Request):
        uid=user(req)['id'];out={}
        with db() as c:inst=[dict(r) for r in c.execute("SELECT symbol,sector FROM instruments WHERE user_id=? AND sector<>'' AND kind IN ('Equity','ETF')",(uid,))]
        for i in inst:
            rows,_=v2.get_rows(uid,i['symbol'])
            if len(rows)<21 or synthetic(rows[-1]['source']) or not 0<=(ist_today()-date.fromisoformat(rows[-1]['date'])).days<=7:continue
            v=rows[-1]['close']/rows[-21]['close']-1;out.setdefault(i['sector'],[]).append(v)
        return {'sectors':[{'sector':s,'sample':len(v),'mean_20_observation_return':sum(v)/len(v)} for s,v in sorted(out.items())],'note':'Equal-weight observed returns of imported current members, heterogeneous dates, not a sector index or survivorship-free rank.'}
