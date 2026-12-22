"""Transparent research engine. No orders and no unverified confidence claims."""
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import brier_score_loss


def analyze(rows, horizon=5, cost_bps=25):
    if horizon not in (1,5,20,60): raise ValueError('Unsupported forecast horizon')
    if not 0 <= cost_bps <= 500: raise ValueError('Cost must be 0–500 basis points')
    d=pd.DataFrame(rows).sort_values('date').reset_index(drop=True)
    minimum=max(160, 4*horizon+110)
    if len(d)<minimum: raise ValueError(f'At least {minimum} daily candles required for this horizon (have {len(d)}).')
    c=d.close.astype(float); o=d.open.astype(float); v=d.volume.astype(float)
    d['r1']=c.pct_change(); d['r5']=c.pct_change(5); d['r20']=c.pct_change(20)
    d['ma20']=c/c.rolling(20).mean()-1; d['ma50']=c/c.rolling(50).mean()-1
    delta=c.diff(); gain=delta.clip(lower=0).rolling(14).mean(); loss=(-delta.clip(upper=0)).rolling(14).mean()
    d['rsi']=100*gain/(gain+loss).replace(0,np.nan); d['rsi']=d.rsi.fillna(50)
    d['volatility']=d.r1.rolling(20).std(); d['range']=(d.high-d.low)/c
    d['volume_ratio']=(v/v.rolling(20).mean().replace(0,np.nan)).fillna(1)
    d['target_return']=c.shift(-horizon)/o.shift(-1)-1
    features=['r1','r5','r20','ma20','ma50','rsi','volatility','range','volume_ratio']
    x=d[features].replace([np.inf,-np.inf],np.nan); y=d.target_return
    valid=np.flatnonzero(x.notna().all(axis=1)&y.notna())
    if len(valid)<70+horizon: raise ValueError('Not enough usable historical observations')
    start=valid[max(60,int(len(valid)*.65))]; last=len(d)-horizon-1
    prob=[]; returns=[]; dates=[]; benchmark=[]; train_counts=[]
    # Non-overlapping evaluation windows, labels purged from training near each boundary.
    model=None; last_fit=-1000
    for i in range(start,last+1,horizon):
        ix=valid[valid+horizon<=i]
        if len(ix)<60 or y.iloc[ix].gt(0).nunique()<2 or x.iloc[i].isna().any(): continue
        if model is None or i-last_fit>=max(20,horizon):
            model=make_pipeline(StandardScaler(),LogisticRegression(max_iter=500,C=.1)); model.fit(x.iloc[ix],y.iloc[ix].gt(0)); last_fit=i
        p=float(model.predict_proba(x.iloc[[i]])[0,1]); realized=float(y.iloc[i]); prob.append(p); returns.append(realized); dates.append(str(d.date.iloc[i+horizon])); benchmark.append(realized); train_counts.append(len(ix))
    if not prob: raise ValueError('Cannot evaluate: insufficient variation or usable test samples')
    ix=valid[valid+horizon<=len(d)-1]
    if y.iloc[ix].gt(0).nunique()<2 or x.iloc[-1].isna().any(): raise ValueError('Cannot train on current data')
    model=make_pipeline(StandardScaler(),LogisticRegression(max_iter=500,C=.1)); model.fit(x.iloc[ix],y.iloc[ix].gt(0))
    p=float(model.predict_proba(x.iloc[[-1]])[0,1]); a=np.array(prob); r=np.array(returns); actual=r>0; buy=a>=.60; cost=cost_bps/10000
    strat=np.where(buy,r-cost,0); base=r-cost; eq=np.r_[1,np.cumprod(1+strat)]; beq=np.r_[1,np.cumprod(1+base)]
    dd=eq/np.maximum.accumulate(eq)-1; brier=float(brier_score_loss(actual,a)); base_brier=float(np.mean((actual-.5)**2))
    n=len(a); hit=float(np.mean((a>=.5)==actual)); eligible=n>=30 and brier<base_brier and eq[-1]>beq[-1] and eq[-1]>1
    signal='WATCH / INSUFFICIENT VALIDATION'
    if eligible: signal='BUY RESEARCH CANDIDATE' if p>=.6 else 'REDUCE / REVIEW CANDIDATE' if p<=.4 else 'HOLD / WAIT'
    return dict(as_of=str(d.date.iloc[-1]),horizon=horizon,candles=len(d),score=round(p,4),signal=signal,eligible=bool(eligible),rsi=round(float(d.rsi.iloc[-1]),2),ma20=round(float(c.rolling(20).mean().iloc[-1]),4),ma50=round(float(c.rolling(50).mean().iloc[-1]),4),last_close=float(c.iloc[-1]),volatility=round(float(d.volatility.iloc[-1])*100,3),samples=n,accuracy=round(hit,4),brier=round(brier,4),baseline_brier=base_brier,net_return=round(float(eq[-1]-1),4),baseline_return=round(float(beq[-1]-1),4),drawdown=round(float(dd.min()),4),trades=int(buy.sum()),cost_bps=cost_bps,curve=[dict(date=dt,strategy=round(float(s),5),benchmark=round(float(b),5)) for dt,s,b in zip(dates,eq[1:],beq[1:])],prices=[dict(date=str(dt),close=float(p)) for dt,p in zip(d.date.tail(120),c.tail(120))],notes=['Score is an uncalibrated logistic model output, not a guaranteed or calibrated probability.','Walk-forward model is refit at least every 20 sessions or each horizon, whichever is longer.','Test uses fixed 0.60 long-entry threshold, next-open entry and horizon-close exit; no shorting.','Benchmark is always-long over the same windows, with the same cost assumption.','Long-horizon tests need substantial history. Costs are user assumptions; taxes, spreads and corporate actions may differ.','Historical tests are not proof of future performance.'])
