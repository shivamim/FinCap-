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

    def test_insufficient(self):
        with self.assertRaises(ValueError):analyze(dataset()[:10])
if __name__=='__main__':unittest.main()
