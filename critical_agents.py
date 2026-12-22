"""V11 research gates: independent challenger, regime, prospective drift and orchestration.

All methods are deterministic, bounded, and read-only. No model promotion or real trading.
"""
import math
from datetime import date,datetime,time
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
from v2 import IST,fingerprint,synthetic

POLICY_VERSION='critical-gates-v11.0'
REQUIRED=('data','technical','fundamental','news','sentiment','prediction','validation','market_regime','quantitative_research','adaptive_learning','portfolio_risk')
def market_regime(rows,benchmark=None):
    """Classify only completed observations; benchmark is optional and separately labelled."""
    if len(rows)<121:return {'status':'unavailable','reason':'Need at least 121 completed sessions'}
    def classify(series):
        cl=np.asarray([r['close'] for r in series],dtype=float)
        ret=np.diff(np.log(cl));vol=np.array([np.std(ret[i-20:i],ddof=1)*np.sqrt(252) for i in range(20,len(ret)+1)])
        curr=float(vol[-1]);ref=vol[:-1][-252:]
        pctl=float(np.mean(ref<=curr))
        ma20=float(np.mean(cl[-20:]));ma100=float(np.mean(cl[-100:]))
        trend='uptrend' if cl[-1]>ma20>ma100 else 'downtrend' if cl[-1]<ma20<ma100 else 'mixed'
        # Thresholds predeclared; not optimized on the instrument.
        shock=abs(float(ret[-1]))>max(.06,4*float(np.std(ret[-61:-1],ddof=1)))
        stress=bool(shock or (pctl>=.95 and curr>=.40))
        return {'as_of':series[-1]['date'],'trend':trend,'volatility_annualized':round(curr,5),'historical_volatility_percentile':round(pctl,5),'latest_log_return':round(float(ret[-1]),5),'shock':bool(shock),'stress':stress}
    instrument=classify(rows)
    broad=None
    if benchmark and len(benchmark)>=121 and benchmark[-1]['date']==rows[-1]['date'] and benchmark[-1]['source'].startswith('Upstox V3 daily / ') and not synthetic(benchmark[-1]['source']):broad=classify(benchmark)
    stressed=instrument['stress'] or bool(broad and broad['stress'])
    return {'status':'review' if stressed else 'ok','instrument':instrument,'benchmark':broad,'scope':'instrument and linked benchmark' if broad else 'instrument only; broad market not verified','blockers':['Exceptional instrument or benchmark volatility'] if stressed else [],'note':'Trailing descriptive regime proxy; no predictive market-regime guarantee.'}

@threadpool_limits.wrap(limits=2)
def quantitative_research(rows,primary):
    """Independent linear challenger uses different features and frozen chronological splits."""
    if not primary:return {'status':'unavailable','reason':'Primary forecast unavailable'}
    d=pd.DataFrame(rows).sort_values('date').reset_index(drop=True)
    h=primary['horizon'];dates=d['date'].astype(str);cl=d.close.astype(float)
    ret=np.log(cl).diff()
    # Separate feature family, not the primary ensemble's volume/RSI/MA features.
    X=pd.DataFrame({'momentum10':np.log(cl/cl.shift(10)),'momentum40':np.log(cl/cl.shift(40)),
                    'downside20':ret.clip(upper=0).rolling(20).std(),'skew40':ret.rolling(40).skew(),
                    'overnight10':np.log(d.open/cl.shift(1)).rolling(10).mean()}).replace([np.inf,-np.inf],np.nan)
    outcome=cl.shift(-h)/d.open.shift(-1)-1;valid=X.notna().all(axis=1)&outcome.notna()
    idx=np.arange(len(d));end_train=np.flatnonzero(dates<=primary['train_end']);end_cal=np.flatnonzero(dates<=primary['calibration_end']);start_test=np.flatnonzero(dates>=primary['test_start'])
    if not len(end_train) or not len(end_cal) or not len(start_test) or X.iloc[-1].isna().any():return {'status':'unavailable','reason':'Challenger feature/split alignment failed'}
    tr=idx[valid&(idx+h<=end_train[-1])]
    # Match the independent primary split boundaries with no label crossing.
    cal=np.arange(end_train[-1]+1,end_cal[-1]-h+1,h);cal=cal[valid.iloc[cal].to_numpy()]
    test=np.arange(start_test[0],len(d)-h,h);test=test[valid.iloc[test].to_numpy()]
    y=outcome.gt(0)
    if len(tr)<100 or min(len(cal),len(test))<30 or y.iloc[tr].nunique()<2 or y.iloc[cal].nunique()<2:return {'status':'unavailable','reason':'Need independent two-class training/calibration and 30 holdout windows'}
    model=make_pipeline(StandardScaler(),LogisticRegression(C=.05,max_iter=500))
    model.fit(X.iloc[tr],y.iloc[tr])
    raw=lambda ii:model.predict_proba(X.iloc[ii])[:,1]
    def logit(p):
        p=np.clip(p,1e-5,1-1e-5);return np.log(p/(1-p)).reshape(-1,1)
    calibration=LogisticRegression(C=1,max_iter=500).fit(logit(raw(cal)),y.iloc[cal])
    p=calibration.predict_proba(logit(raw(test)))[:,1];score=float(calibration.predict_proba(logit(raw([len(d)-1])))[:,1][0])
    obs=y.iloc[test].to_numpy();brier=float(np.mean((p-obs)**2));baseline=float(np.mean((float(y.iloc[tr].mean())-obs)**2));neutral=float(np.mean((.5-obs)**2))
    gap=abs(score-primary['score']);blockers=[]
    if brier>=min(baseline,neutral):blockers.append('Independent challenger did not beat both probability baselines')
    if gap>.20 or (primary['score']>=.60 and score<.50):blockers.append('Primary and challenger forecasts disagree')
    return {'status':'review' if blockers else 'ok','method':'fixed regularized logistic challenger with separate features and chronological calibration','score':round(score,5),'primary_score':primary['score'],'absolute_score_gap':round(gap,5),'brier':round(brier,5),'baseline_brier':round(baseline,5),'neutral_brier':round(neutral,5),'holdout_samples':len(test),'train_end':str(dates.iloc[tr[-1]+h]),'calibration_end':str(dates.iloc[cal[-1]+h]),'test_start':str(dates.iloc[test[0]]),'blockers':blockers,'note':'Challenger is not promoted or blended after observing holdout performance.'}

def adaptive_learning(rows,history,minimum=30):
    """Assess mature, same-source nonoverlapping forecasts; request review, never auto-promote."""
    if not rows:return {'status':'unavailable','reason':'No history'}
    if synthetic(rows[-1]['source']):return {'status':'unavailable','reason':'Synthetic data cannot validate live model performance'}
    bydate={r['date']:r for r in rows};last=rows[-1]['date'];valid=[];previous_exit='';discarded=0
    for p in sorted(history,key=lambda p:(p.get('entry_date') or '',p.get('exit_date') or '',p.get('id',0))):
        a=p.get('anchor');entry=p.get('entry_date');exit=p.get('exit_date')
        if not a or not entry or not exit or not (a<entry<=exit<=last) or entry<=previous_exit or p['source']!=rows[-1]['source'] or a not in bydate or entry not in bydate or exit not in bydate:discarded+=1;continue
        try:
            issued=datetime.fromisoformat(p['issued'])
            observed=[r for r in rows if a<r['date']<=exit]
            if issued.tzinfo is None or issued>=datetime.combine(date.fromisoformat(entry),time(9,15),IST) or len(observed)!=p['horizon'] or observed[0]['date']!=entry or any(r['source']!=p['source'] for r in observed) or not 0<=p['score']<=1:raise ValueError()
        except (ValueError,TypeError,KeyError,IndexError):discarded+=1;continue
        # Recheck historical and realized inputs; later corporate-action revisions invalidate evidence.
        prefix=[r for r in rows if r['date']<=a]
        realized=bydate[exit]['close']/bydate[entry]['open']-1
        if fingerprint(prefix)!=p['prefix_hash'] or not math.isclose(realized,p['actual'],rel_tol=1e-8,abs_tol=1e-10):discarded+=1;continue
        valid.append((p['score'],realized>0));previous_exit=exit
    n=len(valid)
    if n<minimum:return {'status':'unavailable','sample_count':n,'minimum_required':minimum,'discarded':discarded,'reason':'Accumulate nonoverlapping verified prospective outcomes before allowing strategy entries','action':'continue collecting forecasts'}
    p,y=np.array(valid).T;brier=float(np.mean((p-y)**2));half=n//2;earlier=float(np.mean((p[:half]-y[:half])**2));recent=float(np.mean((p[half:]-y[half:])**2))
    blockers=[]
    if brier>=.25 or recent>=.25:blockers.append('Forward probability error fails neutral baseline')
    if recent-earlier>.05:blockers.append('Recent forward probability error deteriorated')
    return {'status':'review' if blockers else 'ok','sample_count':n,'discarded':discarded,'brier':round(brier,5),'recent_brier':round(recent,5),'earlier_brier':round(earlier,5),'brier_drift':round(recent-earlier,5),'direction_accuracy':round(float(np.mean((p>=.5)==y)),5),'minimum_required':minimum,'blockers':blockers,'action':'manual model review / retraining candidate' if blockers else 'continue prospective monitoring','note':'No automatic retraining, selection or promotion on forward evaluation; not proof of profitability.'}

def orchestrate(stages):
    """One fail-closed policy; all named gates require explicit OK evidence."""
    failures=[]
    for name in REQUIRED:
        stage=stages.get(name)
        if not stage or stage.get('status')!='ok':
            detail=(stage or {}).get('evidence',{});reason=detail.get('reason') or '; '.join(detail.get('blockers') or detail.get('flags') or []) or 'not passed'
            failures.append(name.replace('_',' ')+': '+reason)
    model=stages.get('prediction',{}).get('evidence',{})
    if model.get('signal')!='POSITIVE RESEARCH CANDIDATE' or not model.get('eligible') or not .60<=model.get('score',0)<=1:failures.append('No eligible positive directional research signal')
    return {'policy_version':POLICY_VERSION,'status':'review' if failures else 'ok','required':list(REQUIRED),'passed':sum(stages.get(s,{}).get('status')=='ok' for s in REQUIRED),'blockers':failures,'note':'Fail-closed gates; no LLM or worker can override a blocked stage.'}
