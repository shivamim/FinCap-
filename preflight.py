"""Check private deployment configuration, without printing secrets or making network requests."""
import json,os,re,sqlite3
from pathlib import Path
def inspect(env,dbpath):
    checks=[]
    def add(name,ok,required=True):checks.append({'check':name,'status':'ok' if ok else 'missing_or_invalid','required':required})
    owner=env.get('FINCAP_OWNER_EMAIL','').strip().lower()
    add('private mode enabled',env.get('FINCAP_PRIVATE_MODE')=='1')
    add('HTTPS cookie setting',env.get('FINMATE_HTTPS')=='1')
    add('HTTPS origin',bool(re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?',env.get('FINCAP_PUBLIC_ORIGIN',''))))
    add('owner email configured',bool(re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',owner)))
    add('background scheduler enabled',env.get('FINCAP_SCHEDULER','1')!='0')
    db_ok=mfa_ok=False
    try:
        path=Path(dbpath).resolve()
        with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5) as c:
            db_ok=c.execute('PRAGMA quick_check').fetchone()[0]=='ok' and not c.execute('PRAGMA foreign_key_check').fetchone()
            mfa_ok=bool(c.execute('SELECT 1 FROM users JOIN mfa ON mfa.user_id=users.id WHERE users.email=? AND mfa.enabled=1',(owner,)).fetchone())
    except (sqlite3.Error,OSError):pass
    add('database consistency',db_ok);add('owner authenticator enrolled',mfa_ok)
    add('Upstox owner/token configured',bool(env.get('UPSTOX_ACCESS_TOKEN') and owner and env.get('UPSTOX_OWNER_EMAIL','').strip().lower()==owner),False)
    add('Groww owner/token configured',bool(env.get('GROWW_ACCESS_TOKEN') and owner and env.get('GROWW_OWNER_EMAIL','').strip().lower()==owner),False)
    return {'configuration_ready':all(x['status']=='ok' for x in checks if x['required']),'checks':checks,'note':'Local checks only: verify TLS, credentials, backups and target host independently.'}
if __name__=='__main__':
    result=inspect(os.environ,os.getenv('FINMATE_DB',str(Path(__file__).parent/'data'/'finmate.sqlite3')))
    print(json.dumps(result,indent=2));raise SystemExit(0 if result['configuration_ready'] else 1)
