"""Purged chronological train/calibration/holdout ensemble. Research only."""
import numpy as np
import pandas as pd
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import brier_score_loss
from threadpoolctl import threadpool_limits

VERSION='ensemble-v3.0'
@threadpool_limits.wrap(limits=2)
def ensemble(rows,horizon=5,cost_bps=25):
    if horizon not in (1,5,20,60) or not np.isfinite(cost_bps) or not 0<=cost_bps<=500:raise ValueError('Invalid horizon or cost')
    d=pd.DataFrame(rows).sort_values('date').reset_index(drop=True)
    if len(d)<max(400,165*horizon):raise ValueError(f'Need at least {max(400,165*horizon)} daily observations for this horizon and independent calibration/test windows.')
    c=d.close.astype(float);v=d.volume.astype(float);o=d.open.astype(float)
    ret=c.pct_change();delta=c.diff()
    x=pd.DataFrame(dict(r1=ret,r5=c.pct_change(5),r20=c.pct_change(20),r60=c.pct_change(60),ma20=c/c.rolling(20).mean()-1,ma50=c/c.rolling(50).mean()-1,ma100=c/c.rolling(100).mean()-1,vol=ret.rolling(20).std(),range=(d.high-d.low)/c,volume=(v/v.rolling(20).mean().replace(0,np.nan)).fillna(1),rsi=(delta.clip(lower=0).rolling(14).mean()/(delta.abs().rolling(14).mean().replace(0,np.nan))).fillna(.5)))
    x=x.replace([np.inf,-np.inf],np.nan);r=c.shift(-horizon)/o.shift(-1)-1;y=r.gt(0);valid=np.flatnonzero(x.notna().all(axis=1)&r.notna())
    if len(valid)<200 or x.iloc[-1].isna().any():raise ValueError('Insufficient valid features')
    a=int(valid[int(len(valid)*.55)]);b=int(valid[int(len(valid)*.75)])
    train=valid[valid+horizon<a]
    # Choose nonoverlapping horizon windows on fixed session grid.
    valid_set=set(valid.tolist())
    cal=np.array([i for i in range(a,b-horizon,horizon) if i in valid_set],dtype=int)
    test=np.array([i for i in range(b,len(d)-horizon,horizon) if i in valid_set],dtype=int)
    if len(train)<100 or len(cal)<30 or len(test)<30 or y.iloc[train].nunique()<2 or y.iloc[cal].nunique()<2:raise ValueError('Need two-class train/calibration and >=30 independent windows in each calibration and holdout set.')
    lr=make_pipeline(StandardScaler(),LogisticRegression(C=.1,max_iter=500))
    tree=HistGradientBoostingClassifier(max_iter=80,max_leaf_nodes=7,min_samples_leaf=30,learning_rate=.05,random_state=19)
    for model in (lr,tree):model.fit(x.iloc[train],y.iloc[train])
    def raw(ix):return (lr.predict_proba(x.iloc[ix])[:,1]+tree.predict_proba(x.iloc[ix])[:,1])/2
    def logit(p):
        p=np.clip(p,1e-5,1-1e-5);return np.log(p/(1-p)).reshape(-1,1)
    calibrator=LogisticRegression(C=1,max_iter=500).fit(logit(raw(cal)),y.iloc[cal])
    def probs(ix):return calibrator.predict_proba(logit(raw(ix)))[:,1]
    p=probs(test);actual=y.iloc[test].to_numpy();returns=r.iloc[test].to_numpy()
    # Calibration tested only on untouched holdout. Costs fixed before evaluation.
    score=float(probs([len(d)-1])[0]);base_rate=float(y.iloc[train].mean())
    brier=float(brier_score_loss(actual,p));base_brier=float(np.mean((actual-base_rate)**2));neutral=float(np.mean((actual-.5)**2))
    cost=cost_bps/10000;trades=p>=.60;strategy=np.where(trades,returns-cost,0);baseline=returns-cost
    eq=np.r_[1,np.cumprod(1+strategy)];beq=np.r_[1,np.cumprod(1+baseline)]
    draw=float(np.min(eq/np.maximum.accumulate(eq)-1));hit=float(np.mean((p>=.5)==actual))
    # Reliability bins show empirical frequencies, not guaranteed probability calibration.
    bins=[]
    for lo,hi in zip(np.linspace(0,1,6)[:-1],np.linspace(0,1,6)[1:]):
        mask=(p>=lo)&((p<hi) if hi<1 else (p<=hi))
        if mask.any():bins.append(dict(low=round(float(lo),2),high=round(float(hi),2),n=int(mask.sum()),mean_score=round(float(p[mask].mean()),4),observed=round(float(actual[mask].mean()),4)))
    eligible=len(test)>=30 and brier<min(base_brier,neutral) and eq[-1]>1 and eq[-1]>beq[-1] and trades.sum()>=5
    return dict(version=VERSION,as_of=str(d.date.iloc[-1]),horizon=horizon,score=round(score,5),eligible=bool(eligible),signal='POSITIVE RESEARCH CANDIDATE' if eligible and score>=.6 else 'NEGATIVE DIRECTION / REVIEW' if eligible and score<=.4 else 'NO ACTION / INSUFFICIENT EDGE',train=len(train),calibration=len(cal),samples=len(test),train_end=str(d.date.iloc[train[-1]+horizon]),calibration_end=str(d.date.iloc[cal[-1]+horizon]),test_start=str(d.date.iloc[test[0]]),test_end=str(d.date.iloc[test[-1]+horizon]),brier=round(brier,5),baseline_brier=round(base_brier,5),neutral_brier=round(neutral,5),accuracy=round(hit,4),net_return=round(float(eq[-1]-1),4),baseline_return=round(float(beq[-1]-1),4),drawdown=round(draw,4),trades=int(trades.sum()),cost_bps=cost_bps,reliability=bins,raw_model_scores={'logistic':round(float(lr.predict_proba(x.iloc[[-1]])[0,1]),4),'gradient_boosting':round(float(tree.predict_proba(x.iloc[[-1]])[0,1]),4)},notes=['Fixed equal-weight logistic and shallow boosting ensemble. Sigmoid calibration on distinct earlier windows; no model selection on holdout.','Static fitted models are deliberately not retrained on the final holdout. Holdout nonoverlapping windows use next-open to horizon-close returns.','Score calibration may fail under regime change. Returns exclude tax and unmodeled slippage; always-long baseline uses same windows and fee.','This is historical validation, not independently proven future profitability. Negative score is not a short/sell backtest.'])
