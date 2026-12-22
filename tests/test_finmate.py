import sys,os,tempfile,unittest,io,csv
from pathlib import Path
from datetime import date,timedelta
import math,random
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
temp=tempfile.TemporaryDirectory();os.environ['FINMATE_DB']=str(Path(temp.name)/'test.sqlite3')
from fastapi.testclient import TestClient
from app import app
from engine import analyze
def dataset():
    rng=random.Random(42);p=100;d=date(2020,1,1);rows=[]
    for i in range(680):
        d+=timedelta(days=1)
        while d.weekday()>4:d+=timedelta(days=1)
        o=p*(1+rng.uniform(-.005,.005));p=o*(1+.001*math.sin(i/20)+rng.gauss(.0002,.012))
        rows.append(dict(date=d.isoformat(),open=round(o,4),high=round(max(o,p)*1.003,4),low=round(min(o,p)*.997,4),close=round(p,4),volume=100000+rng.randrange(80000)))
    return rows
def csvdata(rows):
    f=io.StringIO();w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows);return f.getvalue()
class TestFlow(unittest.TestCase):
    def test_full_flow(self):
        a=TestClient(app);b=TestClient(app)
        self.assertEqual(a.get('/api/holdings').status_code,401)
        p={'email':'one@example.com','password':'a-test-password'}
        self.assertEqual(a.post('/api/signup',json=p).status_code,200)
        self.assertEqual(b.post('/api/signup',json={'email':'two@example.com','password':'another-password'}).status_code,200)
        h={'symbol':'NSE:TEST','kind':'Equity','quantity':10,'average':100,'mark':120,'mark_date':'2020-01-01','multiplier':1}
        self.assertEqual(a.post('/api/holdings',json=h).status_code,200)
        ident=a.get('/api/holdings').json()[0]['id']
        self.assertEqual(b.get('/api/holdings').json(),[])
        self.assertEqual(b.put('/api/holdings/'+str(ident),json=h).status_code,404)
        self.assertEqual(a.put('/api/holdings/'+str(ident),json={**h,'mark':121}).status_code,200)
        self.assertEqual(a.post('/api/watchlist',json={'symbol':'NSE:TEST'}).status_code,200)
        self.assertEqual(b.get('/api/watchlist').json(),[])
        self.assertEqual(a.post('/api/data',json={'symbol':'TEST','source':'Synthetic test','csv':csvdata(dataset())}).status_code,200)
        r=a.post('/api/research',json={'symbol':'TEST','horizon':5,'cost_bps':25})
        self.assertEqual(r.status_code,200,r.text)
        result=r.json();self.assertGreater(result['samples'],20);self.assertEqual(result['signal'],'DEMO ONLY / NOT TRADEABLE')
        self.assertEqual(len(a.get('/api/runs').json()),1);self.assertEqual(b.get('/api/runs').json(),[])
        self.assertEqual(a.post('/api/data',json={'symbol':'TEST','source':'invalid','csv':'date,open,high,low,close,volume\n2020-01-01,5,2,3,5,100'}).status_code,400)
        self.assertEqual(a.get('/api/data').json()[0]['count'],680)
        self.assertEqual(a.put('/api/profile',json={'goal':'Swing','risk':'Moderate'}).status_code,200)
        self.assertEqual(a.get('/api/profile').json()['goal'],'Swing')
        self.assertEqual(a.post('/api/logout').status_code,200)
        self.assertEqual(a.get('/api/me').status_code,401)
        self.assertEqual(a.post('/api/login',json=p).status_code,200)
        self.assertEqual(a.delete('/api/holdings/'+str(ident)).status_code,200)
        self.assertEqual(a.get('/api/holdings').json(),[])
    def test_v2_workflow(self):
        import v2
        from unittest.mock import patch
        from datetime import datetime,timezone
        from app import db
        a=TestClient(app);b=TestClient(app)
        a.post('/api/signup',json={'email':'v2@example.com','password':'v2-test-password'})
        b.post('/api/signup',json={'email':'v2other@example.com','password':'v2-test-password'})
        self.assertFalse(a.get('/api/v2/status').json()['provider_ready'])
        self.assertEqual(a.post('/api/v2/link',json={'symbol':'NSE:TEST','instrument_key':'NSE_EQ|INE002A01018','kind':'Equity','start':'2022-01-01'}).status_code,403)
        self.assertEqual(a.post('/api/data',json={'symbol':'TEST2','kind':'Equity','source':'Synthetic demo','csv':csvdata(dataset())}).status_code,200)
        self.assertEqual(a.post('/api/v2/paper/start',json={'amount':10000}).status_code,200)
        self.assertEqual(a.post('/api/v2/paper/start',json={'amount':10000}).status_code,409)
        payload={'symbol':'TEST2','side':'BUY','quantity':10,'price':100,'fee_bps':25,'confirmed':True}
        self.assertEqual(a.post('/api/v2/paper/trade',json={**payload,'confirmed':False}).status_code,400)
        self.assertEqual(a.post('/api/v2/paper/trade',json={**payload,'quantity':1000}).status_code,400)
        self.assertEqual(a.post('/api/v2/paper/trade',json=payload).status_code,200)
        self.assertEqual(a.get('/api/v2/paper').json()['cash'],8997.5)
        self.assertEqual(a.post('/api/v2/paper/trade',json={**payload,'side':'SELL','quantity':11}).status_code,400)
        self.assertEqual(a.post('/api/v2/paper/trade',json={**payload,'side':'SELL','quantity':5,'price':110}).status_code,200)
        self.assertEqual(a.get('/api/v2/paper').json()['positions'][0]['quantity'],5)
        self.assertFalse(b.get('/api/v2/paper').json()['initialized'])
        r=a.post('/api/v2/brief',json={'symbols':['TEST2'],'horizon':5,'cost_bps':25})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['research'][0]['signal'],'DEMO ONLY / NOT TRADEABLE')
        a.post('/api/v2/scan',json={'symbols':['TEST2'],'horizon':5})
        self.assertEqual(len(a.get('/api/v2/journal').json()),1)
        self.assertEqual(a.get('/api/v2/journal').json()[0]['status'],'research_only')
        self.assertEqual(b.get('/api/v2/journal').json(),[])
        # Mock documented provider payload; actual connection needs the user's own token.
        dt=(date.today()-timedelta(days=2)).isoformat()
        provider={'candles':[[dt+'T00:00:00+05:30',100,110,99,105,1000,0]]}
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'v2@example.com','UPSTOX_ACCESS_TOKEN':'mock-token'}),patch('v2.upstox_get',return_value=provider):
            link={'symbol':'MOCK','instrument_key':'NSE_EQ|INE002A01018','kind':'Equity','start':dt}
            self.assertEqual(a.post('/api/v2/link',json=link).status_code,200)
            self.assertEqual(b.post('/api/v2/link',json=link).status_code,403)
            self.assertEqual(a.post('/api/v2/link',json={**link,'instrument_key':'NSE_EQ|INE123456789'}).status_code,409)
            self.assertEqual(a.post('/api/data',json={'symbol':'MOCK','source':'test','csv':csvdata(dataset())}).status_code,409)
        # True forward issue versus later first entry and immutable history.
        rows=dataset(); anchor=(date.today()-timedelta(days=2)).isoformat(); base=rows[-1].copy();base['date']=anchor
        rows=rows[:-1]+[base]
        a.post('/api/data',json={'symbol':'FORWARD','kind':'Equity','source':'test provider','csv':csvdata(rows)})
        issue=datetime.combine(date.fromisoformat(anchor),datetime.min.time(),timezone.utc).replace(hour=11)
        with patch('v2.now',return_value=issue+timedelta(days=1)):
            # anchor prior day, simulated issue after next day's open: journal must reject hindsight.
            result=a.post('/api/research',json={'symbol':'FORWARD','horizon':1})
            self.assertEqual(result.status_code,200,result.text)
        nextrow=base.copy();nextrow['date']=(date.fromisoformat(anchor)+timedelta(days=1)).isoformat()
        a.post('/api/data',json={'symbol':'FORWARD','kind':'Equity','source':'test provider','csv':csvdata(rows+[nextrow])})
        self.assertEqual(a.post('/api/v2/reconcile').status_code,200)
        j=[x for x in a.get('/api/v2/journal').json() if x['symbol']=='FORWARD'][0]
        self.assertEqual(j['status'],'retrospective')
        # A forecast with an entry after issue is actually resolved; revised data is excluded.
        a.post('/api/data',json={'symbol':'TRUEFORWARD','kind':'Equity','source':'test provider','csv':csvdata(rows)})
        a.post('/api/data',json={'symbol':'REVISED','kind':'Equity','source':'test provider','csv':csvdata(rows)})
        issue_before=datetime.combine(date.fromisoformat(anchor)+timedelta(days=1),datetime.min.time(),timezone.utc)
        with patch('v2.now',return_value=issue_before):
            for symbol in ['TRUEFORWARD','REVISED']:
                res=a.post('/api/research',json={'symbol':symbol,'horizon':1})
                self.assertEqual(res.status_code,200,res.text)
        a.post('/api/data',json={'symbol':'TRUEFORWARD','kind':'Equity','source':'test provider','csv':csvdata(rows+[nextrow])})
        changed=[dict(x) for x in rows];changed[0]['volume']+=1
        a.post('/api/data',json={'symbol':'REVISED','kind':'Equity','source':'test provider','csv':csvdata(changed+[nextrow])})
        a.post('/api/v2/reconcile')
        journal={x['symbol']:x for x in a.get('/api/v2/journal').json()}
        self.assertEqual(journal['TRUEFORWARD']['status'],'resolved')
        self.assertEqual(journal['REVISED']['status'],'invalid_data_revision')

    def test_v3_agents(self):
        from app import agent_service
        from unittest.mock import patch
        from datetime import datetime,timezone
        from ensemble import ensemble
        import pandas as pd
        sample=Path(__file__).resolve().parents[1]/'examples'/'synthetic_v3_daily.csv'
        rows=pd.read_csv(sample).to_dict('records')
        model=ensemble(rows,5)
        self.assertGreaterEqual(model['calibration'],30)
        self.assertGreaterEqual(model['samples'],30)
        self.assertLess(model['train_end'],model['calibration_end'])
        self.assertLess(model['calibration_end'],model['test_start'])
        self.assertTrue(0<=model['score']<=1)
        a=TestClient(app);b=TestClient(app)
        self.assertEqual(a.post('/api/signup',json={'email':'agent@example.com','password':'agent-test-password'}).status_code,200)
        self.assertEqual(b.post('/api/signup',json={'email':'agentother@example.com','password':'agent-test-password'}).status_code,200)
        self.assertEqual(a.post('/api/data',json={'symbol':'DEMO3','kind':'Equity','source':'Synthetic V3 demo','csv':sample.read_text()}).status_code,200)
        cfg={'symbols':['DEMO3'],'horizon':5,'cost_bps':25,'refresh_provider':False,'fetch_context':False}
        j=a.post('/api/v3/jobs',json=cfg);self.assertEqual(j.status_code,200,j.text);jid=j.json()['id']
        self.assertEqual(a.post('/api/v3/jobs',json=cfg).status_code,409)
        self.assertEqual(b.get('/api/v3/jobs/'+str(jid)).status_code,404)
        self.assertTrue(agent_service['work_one']())
        job=a.get('/api/v3/jobs/'+str(jid)).json()
        self.assertEqual(job['status'],'completed',job)
        evidence=job['result']['reports'][0]['agents']
        self.assertEqual(set(evidence),{'data','technical','fundamental','news','sentiment','prediction','validation','market_regime','quantitative_research','adaptive_learning','portfolio_risk','orchestrator','decision','report'})
        self.assertEqual(evidence['prediction']['status'],'ok')
        self.assertEqual(evidence['orchestrator']['status'],'review')
        self.assertEqual(evidence['adaptive_learning']['status'],'unavailable')
        self.assertIn('quantitative_research',evidence)
        self.assertEqual(len(a.get('/api/v3/health').json()['stages']),14)
        self.assertEqual(evidence['decision']['evidence']['status'],'NO ACTION / REVIEW')
        self.assertEqual(evidence['fundamental']['status'],'unavailable')
        self.assertEqual(evidence['news']['status'],'unavailable')
        self.assertEqual(a.get('/api/v2/journal').json()[0]['version'],'ensemble-v3.0')
        self.assertEqual(a.get('/api/v2/journal').json()[0]['status'],'research_only')
        self.assertEqual(a.post('/api/v3/ask',json={'question':'Why no signal?','job_id':jid}).status_code,200)
        self.assertEqual(b.post('/api/v3/ask',json={'question':'Show evidence','job_id':jid}).status_code,404)
        with patch('agents.local_llm',return_value='Local mock explanation'):
            reply=a.post('/api/v3/ask',json={'question':'Explain','job_id':jid,'use_local_ai':True})
            self.assertEqual(reply.json()['mode'],'local_ai_unverified')
        self.assertEqual(a.put('/api/v3/schedule',json={**cfg,'enabled':True,'at':'18:30'}).status_code,200)
        with patch('agents.utcnow',return_value=datetime(2026,12,21,14,0,tzinfo=timezone.utc)):
            agent_service['schedule_due']();agent_service['schedule_due']()
        jobs=a.get('/api/v3/jobs').json();scheduled=[j for j in jobs if j['kind']=='scheduled']
        self.assertEqual(len(scheduled),1)
        self.assertEqual(b.delete('/api/v3/jobs/'+str(scheduled[0]['id'])).status_code,409)
        self.assertEqual(a.delete('/api/v3/jobs/'+str(scheduled[0]['id'])).status_code,200)
        self.assertEqual(a.delete('/api/v3/schedule').status_code,200)
        self.assertFalse(a.get('/api/v3/schedule').json()['enabled'])
        self.assertEqual(b.get('/api/v3/jobs').json(),[])
        # Exercise successful fundamentals, news and headline-tone stages using documented provider response shapes.
        from app import db
        with db() as c:
            uid=c.execute("SELECT id FROM users WHERE email='agent@example.com'").fetchone()['id']
            c.execute("UPDATE dataset_meta SET provider='upstox',instrument_key='NSE_EQ|INE002A01018' WHERE user_id=? AND symbol='DEMO3'",(uid,))
        def provider_mock(path,token):
            if path.endswith('/key-ratios'):return [{'name':'P/E','company_value':'20','sector_value':'18'}]
            if path.startswith('/v2/news?'):return {'NSE_EQ|INE002A01018':[{'heading':'Company profit rises','summary':'Synthetic test fixture','article_link':'https://example.com/test','published_time':1760000000000}]}
            raise AssertionError(path)
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'agent@example.com','UPSTOX_ACCESS_TOKEN':'synthetic-test-token'}),patch('v2.upstox_get',side_effect=provider_mock):
            item=a.post('/api/v3/jobs',json={**cfg,'fetch_context':True}).json()['id']
            self.assertTrue(agent_service['work_one']())
        evidence=a.get('/api/v3/jobs/'+str(item)).json()['result']['reports'][0]['agents']
        self.assertEqual(evidence['fundamental']['evidence']['ratios'][0]['name'],'P/E')
        self.assertEqual(evidence['news']['status'],'ok')
        self.assertEqual(evidence['sentiment']['evidence']['positive'],1)
        # Start the actual lifespan worker and observe a queued job reaching completion.
        import time
        with TestClient(app) as live:
            self.assertEqual(live.post('/api/login',json={'email':'agent@example.com','password':'agent-test-password'}).status_code,200)
            self.assertTrue(live.get('/api/v3/health').json()['worker_alive'])
            self.assertEqual(live.get('/static/v3.js').status_code,200)
            active=live.post('/api/v3/jobs',json=cfg).json()['id']
            for _ in range(60):
                result=live.get('/api/v3/jobs/'+str(active)).json()
                if result['status'] in ('completed','failed'):break
                time.sleep(.2)
            self.assertEqual(result['status'],'completed',result)
    def test_v4_v8_release(self):
        from app import market_service,settle_virtual,db,collect_alerts
        from unittest.mock import patch
        from datetime import datetime,timezone
        from security import totp
        import time
        a=TestClient(app);b=TestClient(app)
        self.assertEqual(a.post('/api/signup',json={'email':'release@example.com','password':'release-password'}).status_code,200)
        self.assertEqual(b.post('/api/signup',json={'email':'otherrelease@example.com','password':'release-password'}).status_code,200)
        universe='symbol,instrument_key,kind,sector,source\nMOCK4,NSE_EQ|INE002A01018,Equity,Test,Mock fixture'
        self.assertEqual(a.post('/api/v4/universe',json={'csv':universe}).status_code,200)
        self.assertEqual(b.get('/api/v4/universe').json()['total'],0)
        dt=(date.today()-timedelta(days=2)).isoformat()
        def provider(path,token):
            if path.startswith('/v3/historical-candle/'):return {'candles':[[dt+'T00:00:00+05:30',100,110,99,105,10000,0]]}
            if path.startswith('/v3/market-quote/ltp'):return {'NSE_EQ:MOCK4':{'instrument_token':'NSE_EQ|INE002A01018','last_price':105,'cp':103,'volume':10000}}
            if 'corporate-actions' in path:return [{'type':'dividend'}]
            if '/market/holidays' in path:return []
            if '/option/chain' in path:return [{'strike_price':100,'expiry':date.today().isoformat()}]
            raise AssertionError(path)
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'release@example.com','UPSTOX_ACCESS_TOKEN':'mock-token'}),patch('v2.upstox_get',side_effect=provider):
            self.assertEqual(a.post('/api/v4/refresh',json={'symbols':['MOCK4'],'start':dt}).json()['queued'],1)
            self.assertTrue(market_service['step']())
            self.assertEqual(a.get('/api/v4/tasks').json()[0]['status'],'completed')
            self.assertEqual(a.post('/api/v4/quotes',json={'symbols':['MOCK4']}).json()['quotes'][0]['price'],105)
            self.assertEqual(b.post('/api/v4/quotes',json={'symbols':['MOCK4']}).status_code,403)
            self.assertEqual(a.post('/api/v4/actions',json={'symbol':'MOCK4'}).status_code,200)
            self.assertEqual(a.get('/api/v4/calendar').status_code,200)
            self.assertEqual(a.post('/api/v4/options',json={'instrument_key':'NSE_INDEX|Nifty 50','expiry':date.today().isoformat()}).status_code,200)
        self.assertEqual(a.post('/api/v4/quality',json={'symbol':'MOCK4'}).json()['rows'],1)
        self.assertEqual(a.post('/api/v5/options',json={'spot':100,'strike':100,'days':30,'volatility':.25,'rate':.06,'dividend':0,'side':'CALL'}).status_code,200)
        self.assertEqual(a.post('/api/v5/futures',json={'spot':100,'future':101,'days':30,'lot':5}).json()['contract_notional'],505)
        self.assertEqual(a.post('/api/v6/dcf',json={'fcf':1000,'growth':.08,'discount':.12,'terminal':.04,'net_debt':0,'shares':100,'years':5}).status_code,200)
        self.assertEqual(a.post('/api/v6/dcf',json={'fcf':1000,'growth':.08,'discount':.04,'terminal':.04,'net_debt':0,'shares':100,'years':5}).status_code,400)
        self.assertEqual(a.post('/api/v6/macro',json={'series':'CPI','observation_date':dt,'published_date':dt,'value':5,'unit':'percent','source':'Mock fixture'}).status_code,200)
        self.assertEqual(b.get('/api/v6/macro').json(),[])
        for s in ['LEDGER','BENCH']:
            self.assertEqual(a.post('/api/data',json={'symbol':s,'source':'Fixture provider','kind':'Equity','csv':csvdata(dataset())}).status_code,200)
        self.assertEqual(a.post('/api/v5/compare',json={'symbol':'LEDGER','benchmark':'BENCH','horizon':5}).status_code,200)
        self.assertEqual(a.post('/api/v6/allocation',json={'symbols':['LEDGER','BENCH']}).status_code,400) # stale fixture cannot support allocation
        e={'external_id':'deposit','date':dt,'type':'DEPOSIT','amount':10000}
        self.assertEqual(a.post('/api/v6/ledger',json=e).status_code,200)
        self.assertEqual(a.post('/api/v6/ledger',json=e).status_code,409)
        buy={'external_id':'buy','date':dt,'type':'BUY','symbol':'LEDGER','quantity':10,'price':100,'fee':10}
        self.assertEqual(a.post('/api/v6/ledger',json=buy).status_code,200)
        self.assertEqual(a.post('/api/v6/ledger',json={**buy,'external_id':'invalid','quantity':1000}).status_code,400)
        sell={'external_id':'sell','date':dt,'type':'SELL','symbol':'LEDGER','quantity':5,'price':120,'fee':5}
        self.assertEqual(a.post('/api/v6/ledger',json=sell).status_code,200)
        ledger=a.get('/api/v6/ledger').json()
        self.assertEqual(ledger['positions'][0]['quantity'],5);self.assertEqual(ledger['realized'],90)
        self.assertEqual(b.get('/api/v6/ledger').json()['cash'],0)
        self.assertEqual(a.post('/api/v2/paper/start',json={'amount':10000}).status_code,200)
        # Prospective order uses future open observed only after creation.
        issue=datetime.combine(date.today()-timedelta(days=1),datetime.min.time(),timezone.utc)
        entry=(date.today()-timedelta(days=1)).isoformat()
        row=dict(date=dt,open=100,high=110,low=99,close=105,volume=10000)
        self.assertEqual(a.post('/api/data',json={'symbol':'VIRT','kind':'Equity','source':'Fixture non-market test','csv':csvdata([row])}).status_code,200)
        with patch('execution.now',return_value=issue):
            order=a.post('/api/v7/orders',json={'reference':'nextopen','symbol':'VIRT','side':'BUY','quantity':5,'fee_bps':25,'slippage_bps':10,'confirmed':True})
            self.assertEqual(order.status_code,200,order.text)
        self.assertEqual(a.post('/api/data',json={'symbol':'VIRT','source':'Fixture non-market test','kind':'Equity','csv':csvdata([row,{**row,'date':entry,'open':102}])}).status_code,200)
        self.assertEqual(a.post('/api/v7/settle').json()['filled'],1)
        self.assertEqual(a.post('/api/v7/settle').json()['filled'],0)
        self.assertEqual(a.get('/api/v7/orders').json()[0]['status'],'filled')
        self.assertEqual(b.get('/api/v7/orders').json(),[])
        collect_alerts();collect_alerts()
        inbox=a.get('/api/v8/alerts').json()
        self.assertEqual(sum(x['title']=='Virtual order filled' for x in inbox),1)
        self.assertEqual(b.get('/api/v8/alerts').json(),[])
        self.assertEqual(a.post('/api/v8/alerts/read').status_code,200)
        self.assertTrue(all(x['seen'] for x in a.get('/api/v8/alerts').json()))
        self.assertEqual(a.get('/healthz').status_code,200);self.assertEqual(a.get('/readyz').status_code,200)
        self.assertEqual(a.get('/static/release.js').status_code,200)
        sec=a.post('/api/v8/mfa/start',json={'password':'release-password'}).json()['secret']
        base=int(time.time())//30
        self.assertEqual(a.post('/api/v8/mfa/enable',json={'password':'release-password','code':totp(sec,base)}).status_code,200)
        self.assertTrue(a.get('/api/v8/status').json()['mfa_enabled'])
        self.assertEqual(a.post('/api/logout').status_code,200)
        self.assertEqual(a.post('/api/login',json={'email':'release@example.com','password':'release-password','code':totp(sec,base)}).status_code,401)
        self.assertEqual(a.post('/api/login',json={'email':'release@example.com','password':'release-password','code':totp(sec,base+1)}).status_code,200)
    def test_v9_automation(self):
        from app import db,operations_service,deliver_alert,collect_alerts
        from operations import bars
        from critical_agents import POLICY_VERSION
        from unittest.mock import patch
        from datetime import datetime,timezone
        from v2 import fingerprint,IST
        import json
        a=TestClient(app);b=TestClient(app)
        with db() as c:c.execute('DELETE FROM auth_attempts')
        self.assertEqual(a.post('/api/signup',json={'email':'automation@example.com','password':'automation-password'}).status_code,200)
        self.assertEqual(b.post('/api/signup',json={'email':'isolation@example.com','password':'isolation-password'}).status_code,200)
        self.assertIsNone(a.get('/api/v9/strategy').json()['policy'])
        self.assertEqual(a.put('/api/v9/strategy',json={'enabled':True}).status_code,400)
        t=datetime(2026,6,10,4,tzinfo=timezone.utc)
        anchor=(t.astimezone(IST).date()-timedelta(days=1)).isoformat()
        src='Upstox V3 daily / NSE_EQ|TEST / adjustment unverified'
        with db() as c:
            uid=c.execute("SELECT id FROM users WHERE email='automation@example.com'").fetchone()[0]
            c.execute('INSERT INTO dataset_meta VALUES(?,?,?,?,?,?,?)',(uid,'AUTO','Equity','upstox','NSE_EQ|TEST',anchor,t.isoformat()))
            c.execute('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)',(uid,'AUTO',anchor,100,110,95,100,100000,src))
        with patch('operations.now',return_value=t):
            with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'automation@example.com','UPSTOX_ACCESS_TOKEN':'mock'}):
                self.assertEqual(a.put('/api/v9/maintenance',json={'enabled':True,'symbols':['AUTO']}).status_code,200)
                operations_service['daily']();operations_service['daily']()
                self.assertEqual(len(a.get('/api/v4/tasks').json()),1)
                self.assertEqual(b.get('/api/v9/maintenance').json()['symbols'],[])
            self.assertEqual(a.put('/api/v9/strategy',json={'enabled':True,'confirmed':True}).status_code,200)
            with db() as c:
                model={'version':'fixture','score':.8,'eligible':True,'signal':'POSITIVE RESEARCH CANDIDATE','as_of':anchor,'horizon':1}
                decision={'status':'RESEARCH CANDIDATE / HUMAN REVIEW','blockers':[]}
                info={'kind':'Equity'}
                def report(s,d):
                    return {'symbol':s,'agents':{'decision':{'evidence':d},'prediction':{'evidence':model},'data':{'status':'ok','evidence':info},'orchestrator':{'status':'ok','evidence':{'policy_version':POLICY_VERSION,'blockers':[]}}}}
                result={'reports':[report('AUTO',decision),report('BLOCKED',{'status':'NO ACTION / REVIEW','blockers':['missing data']})]}
                c.execute("INSERT INTO agent_jobs(user_id,kind,config,status,created,finished,result) VALUES(?, 'manual','{}','completed',?,?,?)",(uid,t.isoformat(),t.isoformat(),json.dumps(result)))
                c.execute('INSERT INTO predictions(user_id,symbol,horizon,anchor,issued,source,version,score,signal,prefix_hash,status) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid,'AUTO',1,anchor,t.isoformat(),src,'fixture',.8,decision['status'],fingerprint(bars(c,uid,'AUTO')),'pending'))
            operations_service['strategy']();operations_service['strategy']()
        state=a.get('/api/v9/strategy').json()
        self.assertEqual(len(state['orders']),1);self.assertEqual(state['orders'][0]['status'],'pending')
        self.assertEqual(len(state['reviews']),2);self.assertEqual(b.get('/api/v9/strategy').json()['orders'],[])
        with db() as c:
            c.execute('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)',(uid,'AUTO','2026-06-11',100,110,95,100,100000,src))
        with patch('operations.now',return_value=t+timedelta(days=2)):
            operations_service['strategy']();operations_service['strategy']()
        state=a.get('/api/v9/strategy').json()
        self.assertEqual(state['orders'][0]['status'],'filled');self.assertEqual(len(state['positions']),1)
        self.assertLess(state['policy']['cash'],state['policy']['capital'])
        with db() as c:c.execute('INSERT INTO candles VALUES(?,?,?,?,?,?,?,?,?)',(uid,'AUTO','2026-06-12',102,110,95,103,100000,src))
        with patch('operations.now',return_value=t+timedelta(days=3)):operations_service['strategy']()
        self.assertEqual(a.get('/api/v9/strategy').json()['orders'][0]['side'],'SELL')
        self.assertEqual(a.put('/api/v9/strategy',json={'enabled':False}).status_code,200)
        self.assertEqual(a.get('/api/v9/strategy').json()['orders'][0]['status'],'cancelled')
        self.assertEqual(a.get('/static/operations.js').status_code,200)
        collect_alerts()
        self.assertFalse(a.get('/api/v9/delivery').json()['enabled'])
        self.assertEqual(a.put('/api/v9/delivery',json={'enabled':True,'confirmed':True}).status_code,400)
        creds={'FINCAP_TELEGRAM_OWNER_EMAIL':'automation@example.com','FINCAP_TELEGRAM_BOT_TOKEN':'123456:abcdefghijklmnopqrstuvwxyz','FINCAP_TELEGRAM_CHAT_ID':'123456'}
        with patch.dict(os.environ,creds),patch('delivery.send',return_value=True) as sender:
            self.assertEqual(a.put('/api/v9/delivery',json={'enabled':True,'confirmed':True}).status_code,200)
            self.assertEqual(b.put('/api/v9/delivery',json={'enabled':True,'confirmed':True}).status_code,400)
            deliver_alert();sender.assert_not_called()
            with db() as c:c.execute("INSERT INTO inbox(user_id,event_key,title,message,created) VALUES(?,?,?,?,?)",(uid,'fixture-new','New','No message content should be sent',t.isoformat()))
            deliver_alert();deliver_alert();sender.assert_called_once_with(creds['FINCAP_TELEGRAM_BOT_TOKEN'],creds['FINCAP_TELEGRAM_CHAT_ID'])
            self.assertEqual(a.get('/api/v9/delivery').json()['counts'],{'sent':1})

    def test_v10_final_release(self):
        from app import db,DB
        from final_release import clean_catalog
        from recovery import recover
        from preflight import inspect
        from unittest.mock import patch
        import sqlite3
        a=TestClient(app);b=TestClient(app)
        with db() as c:c.execute('DELETE FROM auth_attempts')
        self.assertEqual(a.post('/api/signup',json={'email':'final@example.com','password':'final-password'}).status_code,200)
        self.assertEqual(b.post('/api/signup',json={'email':'final-other@example.com','password':'final-password'}).status_code,200)
        item={'instrument_key':'NSE_EQ|INE002A01018','segment':'NSE_EQ','exchange':'NSE','instrument_type':'EQ','trading_symbol':'RELIANCE','name':'Fixture security','lot_size':1}
        self.assertEqual(a.post('/api/v10/catalog/sync',json={'exchange':'NSE'}).status_code,403)
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'final@example.com','UPSTOX_ACCESS_TOKEN':'mock'}),patch('final_release.download',return_value=[item,{**item,'instrument_type':'BE'}]):
            self.assertEqual(a.post('/api/v10/catalog/sync',json={'exchange':'NSE'}).json()['count'],1)
            self.assertEqual(a.post('/api/v10/catalog/sync',json={'exchange':'NSE'}).status_code,429)
            self.assertEqual(b.get('/api/v10/catalog').json()['total'],0)
        self.assertEqual(a.get('/api/v10/catalog?q=RELIANCE').json()['total'],1)
        track={'instrument_key':item['instrument_key'],'alias':'NSE:RELIANCE','kind':'Equity'}
        self.assertEqual(a.post('/api/v10/catalog/track',json=track).status_code,200)
        self.assertEqual(a.post('/api/v10/catalog/track',json={**track,'alias':'DUP'}).status_code,409)
        self.assertEqual(b.post('/api/v10/catalog/track',json=track).status_code,404)
        start=(date.today()-timedelta(days=5)).isoformat()
        second=(date.today()-timedelta(days=4)).isoformat()
        payload={'candles':[[start+'T00:00:00+05:30',100,110,90,105,1000,0],[second+'T00:00:00+05:30',105,110,90,106,1000,0]]}
        link={'symbol':'NSE:RELIANCE','instrument_key':item['instrument_key'],'kind':'Equity','start':start}
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'final@example.com','UPSTOX_ACCESS_TOKEN':'mock'}),patch('v2.upstox_get',return_value=payload):
            self.assertEqual(a.post('/api/v2/link',json=link).status_code,200)
        with patch.dict(os.environ,{'UPSTOX_OWNER_EMAIL':'final@example.com','UPSTOX_ACCESS_TOKEN':'mock'}),patch('v2.upstox_get',return_value={'candles':payload['candles'][1:]}):
            self.assertEqual(a.post('/api/v2/link',json=link).status_code,502)
        self.assertEqual(next(x for x in a.get('/api/data').json() if x['symbol']=='NSE:RELIANCE')['count'],2)

        rows=[dict(date='2024-01-01',open=100,high=100,low=100,close=100,volume=0),dict(date='2024-09-01',open=90,high=90,low=90,close=90,volume=0),dict(date='2025-01-01',open=110,high=110,low=110,close=110,volume=0)]
        self.assertEqual(a.post('/api/data',json={'symbol':'NAVTEST','kind':'Mutual Fund','source':'Synthetic fixture','csv':csvdata(rows)}).status_code,200)
        result=a.post('/api/v10/nav',json={'symbol':'NAVTEST'}).json()
        self.assertAlmostEqual(result['total_return'],.1);self.assertAlmostEqual(result['max_drawdown'],-.1);self.assertTrue(result['synthetic'])
        self.assertEqual(b.post('/api/v10/nav',json={'symbol':'NAVTEST'}).status_code,400)
        self.assertEqual(a.get('/api/v10/readiness').json()['catalog_instruments'],1)
        self.assertEqual(a.get('/static/final-release.js').status_code,200)
        with tempfile.TemporaryDirectory() as d:
            backup=Path(d)/'backup.sqlite3';destination=Path(d)/'restored.sqlite3'
            src=sqlite3.connect(DB);dst=sqlite3.connect(backup);src.backup(dst);dst.close();src.close()
            recover(backup,destination)
            with sqlite3.connect(destination) as c:
                self.assertEqual(c.execute('SELECT count(*) FROM sessions').fetchone()[0],0)
                self.assertEqual(c.execute('SELECT count(*) FROM agent_schedules').fetchone()[0],0)
                self.assertEqual(c.execute('SELECT count(*) FROM exchange_catalog').fetchone()[0],1)
            with self.assertRaises(ValueError):recover(backup,destination)
            result=inspect({},destination);self.assertFalse(result['configuration_ready'])
            self.assertTrue(any(i['check']=='database consistency' and i['status']=='ok' for i in result['checks']))
    def test_v11_critical_agents(self):
        from critical_agents import market_regime,quantitative_research,adaptive_learning,orchestrate,REQUIRED
        from v2 import fingerprint,IST
        from datetime import datetime,time,timezone
        from ensemble import ensemble
        import pandas as pd
        sample=Path(__file__).resolve().parents[1]/'examples'/'synthetic_v3_daily.csv'
        raw=pd.read_csv(sample).to_dict('records')
        primary=ensemble(raw,5);challenger=quantitative_research(raw,primary)
        self.assertIn(challenger['status'],('ok','review'))
        self.assertLess(challenger['train_end'],challenger['calibration_end'])
        self.assertLess(challenger['calibration_end'],challenger['test_start'])
        self.assertGreaterEqual(challenger['holdout_samples'],30)
        self.assertEqual(quantitative_research(raw,None)['status'],'unavailable')
        src='Upstox V3 daily / NSE_EQ|FIXTURE / adjustment unverified'
        rows=[]
        for i in range(160):
            d=date(2025,1,1)+timedelta(days=i)
            price=100+i*.1
            rows.append(dict(date=d.isoformat(),open=price,high=price+1,low=price-1,close=price+.1,volume=100000,source=src))
        self.assertEqual(market_regime(rows)['status'],'ok')
        shock=[dict(r) for r in rows];shock[-1]['close']*=.70
        self.assertEqual(market_regime(shock)['status'],'review')
        history=[]
        for i in range(30,100,2):
            anchor=rows[i]['date'];entry=rows[i+1]['date']
            issued=datetime.combine(date.fromisoformat(entry),time(8,0),IST).isoformat()
            history.append({'id':i,'anchor':anchor,'entry_date':entry,'exit_date':entry,'issued':issued,'horizon':1,'source':src,'prefix_hash':fingerprint(rows[:i+1]),'score':.85,'actual':rows[i+1]['close']/rows[i+1]['open']-1})
        audit=adaptive_learning(rows,history);self.assertEqual(audit['status'],'ok');self.assertEqual(audit['sample_count'],35)
        self.assertEqual(adaptive_learning(rows,history[:5])['status'],'unavailable')
        reversed_scores=[{**p,'score':.1} if i>=17 else p for i,p in enumerate(history)]
        self.assertEqual(adaptive_learning(rows,reversed_scores)['status'],'review')
        revised=[dict(r) for r in rows];revised[0]['close']+=.01
        self.assertEqual(adaptive_learning(revised,history)['sample_count'],0)
        duplicates=history+[dict(history[0],id=999)]
        self.assertEqual(adaptive_learning(rows,duplicates)['sample_count'],35)
        retrospective=[{**p,'issued':datetime.combine(date.fromisoformat(p['entry_date']),time(10),IST).isoformat()} for p in history]
        self.assertEqual(adaptive_learning(rows,retrospective)['sample_count'],0)
        stages={s:{'status':'ok','evidence':{}} for s in REQUIRED};stages['prediction']['evidence']={'signal':'POSITIVE RESEARCH CANDIDATE','eligible':True,'score':.7}
        self.assertEqual(orchestrate(stages)['status'],'ok')
        stages['adaptive_learning']={'status':'unavailable','evidence':{'reason':'insufficient forward samples'}}
        self.assertEqual(orchestrate(stages)['status'],'review')
        self.assertTrue(any('adaptive learning' in x for x in orchestrate(stages)['blockers']))
    def test_insufficient(self):
        with self.assertRaises(ValueError):analyze(dataset()[:10])
if __name__=='__main__':unittest.main()
