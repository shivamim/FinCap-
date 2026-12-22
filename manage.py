"""Local administrative commands. Run only from the trusted host."""
import argparse, getpass, os, sqlite3, secrets,base64
from pathlib import Path
from datetime import datetime,timezone
from app import db,DB,password
from security import match_counter
def backup(dest):
    path=Path(dest).expanduser().resolve()
    if path.exists() or path==DB.resolve():raise SystemExit('Choose a new backup filename.')
    path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    src=sqlite3.connect(DB);dst=sqlite3.connect(path)
    try:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('Backup integrity check failed')
    finally:src.close();dst.close()
    try:path.chmod(0o600)
    except OSError:pass
    print('Verified backup created:',path)
def owner(email):
    if os.getenv('FINCAP_OWNER_EMAIL') and email!=os.getenv('FINCAP_OWNER_EMAIL').strip().lower():raise SystemExit('Email must match FINCAP_OWNER_EMAIL')
    p=getpass.getpass('New owner password (12+ characters): ')
    if not 12<=len(p)<=128 or getpass.getpass('Repeat password: ')!=p:raise SystemExit('Password criteria/match failed.')
    secret=base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')
    print('Add this private TOTP secret to your authenticator (FinCap):',secret)
    counter=match_counter(secret,input('Current 6-digit code: ').strip())
    if counter is None:raise SystemExit('Authenticator verification failed; owner unchanged.')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        r=c.execute('SELECT id FROM users WHERE email=?',(email,)).fetchone()
        if r:
            uid=r['id'];c.execute('UPDATE users SET password=? WHERE id=?',(password(p),uid))
        else:uid=c.execute('INSERT INTO users(email,password) VALUES(?,?)',(email,password(p))).lastrowid
        c.execute('INSERT OR REPLACE INTO mfa VALUES(?,?,1,?)',(uid,secret,counter));c.execute('DELETE FROM sessions WHERE user_id=?',(uid,))
        c.execute('INSERT INTO security_events(user_id,event,created) VALUES(?,?,?)',(uid,'local_owner_recovery',datetime.now(timezone.utc).isoformat()))
    print('Owner ready. Wait for next authenticator code before login.')
if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Local FinCap maintenance');sub=parser.add_subparsers(dest='cmd',required=True)
    b=sub.add_parser('backup');b.add_argument('destination');o=sub.add_parser('owner');o.add_argument('email')
    a=parser.parse_args()
    if a.cmd=='backup':backup(a.destination)
    else:owner(a.email.strip().lower())
