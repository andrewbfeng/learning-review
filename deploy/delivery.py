"""Trusted host-side updater. Never import or execute downloaded files as root."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

REPO = 'andrewbfeng/learning-review'
API = 'https://api.github.com/repos/' + REPO
ROOT = Path('/opt/learning-review')
FILES = ('server.py','index.html','ui.js')
WORKFLOW = '.github/workflows/ci.yml'


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def get(url):
    with urlopen(Request(url, headers={'User-Agent':'learning-review-delivery'}), timeout=20) as r:
        data = r.read(2_000_001)
        check(len(data)<=2_000_000,'response too large')
        return json.loads(data)


def blob_id(data):
    return hashlib.sha1(b'blob %d\0' % len(data)+data).hexdigest()


def verify_blob(data, expected):
    check(blob_id(data) == expected, 'Git blob mismatch')


def passed(run, sha):
    return (run.get('head_sha')==sha and run.get('event')=='push'
            and run.get('head_branch')=='main' and run.get('path')==WORKFLOW
            and run.get('status')=='completed' and run.get('conclusion')=='success'
            and (run.get('head_repository') or {}).get('full_name')==REPO)


def valid(sha):
    check(isinstance(sha,str) and re.fullmatch('[0-9a-f]{40}',sha), 'expected full commit SHA')
    return sha


def head():
    return valid(get(API+'/git/ref/heads/main')['object']['sha'])


def descendant(old, new):
    if old and old!=new:
        relation = get(API+f'/compare/{old}...{new}?per_page=1')
        check(relation['status']=='ahead','refusing non-forward deployment')


def fetch():
    sha = head()
    runs = get(API+'/actions/workflows/ci.yml/runs?branch=main&event=push&head_sha='+sha+'&per_page=1')
    check(runs['workflow_runs'] and passed(runs['workflow_runs'][0],sha),'current main CI not successful')
    tree = get(API+'/git/trees/'+sha+'?recursive=1')
    check(not tree['truncated'],'incomplete Git tree')
    entries = {r['path']:r for r in tree['tree']}
    check({p for p in entries if p.startswith('app/')}=={'app/'+f for f in FILES},
          'app layout changed, operator review needed')
    for path in [WORKFLOW,'deploy/delivery.py','deploy/learning-review@.service',
                 'deploy/learning-review-update.service','deploy/learning-review-update.timer']:
        verify_blob((ROOT/'ops'/Path(path).name).read_bytes(),entries[path]['sha'])
    files = {}
    for name in FILES:
        item = entries['app/'+name]
        check(item['type']=='blob' and item['mode']=='100644' and item['size']<=500000,'unexpected file')
        oid = valid(item['sha'])
        blob = get(API+'/git/blobs/'+oid)
        check(blob['encoding']=='base64','invalid encoding')
        files[name] = base64.b64decode(blob['content'])
        verify_blob(files[name],oid)
    check(head()==sha,'main changed during download')
    return sha,files


def current(stage):
    path = ROOT/stage
    if path.is_symlink():
        return valid(path.readlink().name)
    check(not path.exists(),'unexpected service directory')
    return None


def switch(stage, sha):
    link = ROOT/(stage+'.tmp')
    link.unlink(missing_ok=True)
    link.symlink_to(ROOT/'releases'/valid(sha))
    link.replace(ROOT/stage)


def restart(stage):
    subprocess.run(['systemctl','restart','learning-review@'+stage+'.service'],check=True,timeout=40)


def health(stage, sha):
    port = {'demo':18731,'prod':18732}[stage]
    for _ in range(20):
        try:
            if get(f'http://127.0.0.1:{port}/health')==dict(stage=stage,version=sha):
                return
        except (OSError,ValueError):
            pass
        time.sleep(0.5)
    raise RuntimeError('health check failed')


def backup(stage):
    db = Path('/var/lib/learning-review-'+stage+'/notebook.db')
    if not db.exists():
        return
    folder = ROOT/'backups'/stage
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    target = folder/(str(time.time_ns())+'.db')
    src = sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)
    dest = sqlite3.connect(target)
    try:
        src.backup(dest)
        check(dest.execute('PRAGMA integrity_check').fetchone()==('ok',),'bad backup')
    finally:
        src.close()
        dest.close()
    for stale in sorted(folder.glob('*.db'))[:-5]:
        stale.unlink()


def digest(path):
    return {f:hashlib.sha256((path/f).read_bytes()).hexdigest() for f in FILES}


def apply(stage, sha):
    old = current(stage)
    path = ROOT/'releases'/valid(sha)
    accepted = ROOT/'accepted.json'
    if stage=='demo':
        remote,files = fetch()
        check(sha==remote,'expected current CI-tested main')
        descendant(old,sha)
        if not path.exists():
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                for name in FILES:
                    p = Path(tmp)/name
                    p.write_bytes(files[name])
                    p.chmod(0o644)
                Path(tmp).chmod(0o755)
                Path(tmp).rename(path)
        check(all((path/f).read_bytes()==files[f] for f in FILES),'local release differs')
    else:
        check(stage=='prod' and current('demo')==sha and accepted.exists(),'not the running DEMO')
        check(json.loads(accepted.read_text())=={'sha':sha,'files':digest(path)},'unverified DEMO')
        health('demo',sha)
        descendant(old,sha)
    if old!=sha:
        backup(stage)
        switch(stage,sha)
        try:
            restart(stage)
            health(stage,sha)
        except Exception:
            if old:
                switch(stage,old)
                restart(stage)
                health(stage,old)
            else:
                (ROOT/stage).unlink()
                subprocess.run(['systemctl','stop','learning-review@'+stage+'.service'],check=True)
            raise
    else:
        health(stage,sha)
    if stage=='demo':
        tmp = ROOT/'accepted.tmp'
        tmp.write_text(json.dumps({'sha':sha,'files':digest(path)}))
        tmp.replace(accepted)
    print(stage,sha,'healthy')


def main(args):
    os.umask(0o077)
    with (ROOT/'delivery.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if args==['demo']:
            sha = head()
            if current('demo')==sha and (ROOT/'accepted.json').exists():
                accepted=json.loads((ROOT/'accepted.json').read_text())
                if accepted=={'sha':sha,'files':digest(ROOT/'releases'/sha)}:
                    health('demo',sha)
                    print('demo',sha,'unchanged')
                    return
            apply('demo',sha)
        elif len(args)==2 and args[0]=='promote':
            apply('prod',args[1])
        else:
            raise SystemExit('use demo or promote FULL_SHA')


if __name__=='__main__':
    main(sys.argv[1:])
