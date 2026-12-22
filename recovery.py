"""Offline recovery into a new database file; never overwrite a live database."""
import os,sqlite3
from pathlib import Path
def recover(source,destination):
    src=Path(source).expanduser().resolve();dst=Path(destination).expanduser().resolve()
    if not src.is_file() or dst.exists() or src==dst:raise ValueError('Use a verified existing backup and a new destination')
    dst.parent.mkdir(parents=True,exist_ok=True)
    # Reserve new file with private permissions before SQLite opens it.
    fd=os.open(dst,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    try:
        with sqlite3.connect(src.as_uri()+'?mode=ro',uri=True) as a,sqlite3.connect(dst) as b:
            if a.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Source integrity check failed')
            required={'users','sessions','candles','dataset_meta','agent_jobs','virtual_orders'}
            present={r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.issubset(present):raise ValueError('Not a supported FinCap backup')
            a.backup(b)
            if b.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or b.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('Recovery database validation failed')
            b.execute('DELETE FROM sessions')
            if 'agent_schedules' in present:b.execute('DELETE FROM agent_schedules')
            # Avoid replaying old queued work after a restoration.
            for table,col in (('data_policy','enabled'),('strategy_policy','enabled'),('notification_policy','enabled'),('agent_schedules','enabled')):
                if table in present and col in {r[1] for r in b.execute('PRAGMA table_info('+table+')')}:b.execute('UPDATE '+table+' SET '+col+'=0')
            for table in ('agent_jobs','refresh_tasks','virtual_orders','strategy_orders'):
                if table in present:b.execute("UPDATE "+table+" SET status='cancelled' WHERE status IN ('queued','running','pending')")
    except BaseException:
        dst.unlink(missing_ok=True)
        raise
    return dst
if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('backup');p.add_argument('new_database')
    a=p.parse_args();print('Recovered private copy:',recover(a.backup,a.new_database))
