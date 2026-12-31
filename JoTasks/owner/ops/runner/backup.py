from pathlib import Path
import hashlib,json,os,shutil,sqlite3,subprocess,time
from contextlib import closing
R=Path('/home/jo-operator/jotasks-runner-interface-20261023');B=R/('backup-'+str(time.time_ns()));B.mkdir(mode=0o700)
def run(args):return subprocess.check_output(args,text=True,stderr=subprocess.PIPE,timeout=60,env={**os.environ,'GIT_OPTIONAL_LOCKS':'0'})
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
manifest={'time':time.time(),'hardware_action':'NONE','files':{},'restores':{}}
for name,path in [('tasks','/home/jo-operator/JoTasks'),('control','/home/jo-operator/JoHome')]:
    bundle=B/(name+'.bundle');run(['git','-C',path,'bundle','create',str(bundle),'--all'])
    restore=B/(name+'-restored');run(['git','clone','--quiet',str(bundle),str(restore)])
    original=run(['git','-C',path,'rev-parse','HEAD']).strip()
    run(['git','-C',str(restore),'checkout','--detach',original])
    assert run(['git','-C',str(restore),'rev-parse','HEAD^{tree}'])==run(['git','-C',path,'rev-parse','HEAD^{tree}'])
    run(['git','-C',str(restore),'fsck','--full'])
    manifest['files'][bundle.name]=digest(bundle);manifest['restores'][name]=original
source=Path('/home/jo-operator/.local/share/jotasks-reference/jobs.sqlite3')
with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=5)) as a,closing(sqlite3.connect(B/'jobs.sqlite3')) as b:a.backup(b)
shutil.copyfile(B/'jobs.sqlite3',B/'restored.sqlite3')
assert digest(B/'jobs.sqlite3')==digest(B/'restored.sqlite3')
for name in ('jobs.sqlite3','restored.sqlite3'):
    with closing(sqlite3.connect((B/name).as_uri()+'?mode=ro&immutable=1',uri=True)) as c:
        assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
        manifest['restores'][name]={'jobs':c.execute('select count(*) from jobs').fetchone()[0]}
    manifest['files'][name]=digest(B/name)
for unit in ('jotasks.service','jotasks-control.service','johome-app.service'):
    text=run(['systemctl','--user','show',unit,'-p','ExecStart','-p','WorkingDirectory','-p','ProtectSystem','-p','ProtectHome','-p','NoNewPrivileges','-p','ReadWritePaths','-p','PrivateNetwork'])
    path=B/(unit+'.txt');path.write_text(text);manifest['files'][path.name]=digest(path)
    drop=Path('/home/jo-operator/.config/systemd/user')/(unit+'.d')/'90-p0-approved-head.conf'
    backup=B/(unit+'.dropin');shutil.copyfile(drop,backup);manifest['files'][backup.name]=digest(backup)
manifest['ahead_sha256']=hashlib.sha256(run(['git','-C','/home/jo-operator/JoTasks','log','--format=%H %s','@{u}..HEAD']).encode()).hexdigest()
assert manifest['ahead_sha256']=='17d393911ce99ec522dd865b23cfe00614f50af38e273f7bf6ee234363870e70'
(B/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
(R/'backup-current.txt').write_text(str(B)+'\n')
print('FRESH_BUNDLES_AND_SQLITE_ACTUALLY_RESTORED',B)
