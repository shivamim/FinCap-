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
    def test_insufficient(self):
        with self.assertRaises(ValueError):analyze(dataset()[:10])
if __name__=='__main__':unittest.main()
