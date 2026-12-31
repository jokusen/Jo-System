"""UID1000-only reversible switch of the existing owner and proxy."""
from pathlib import Path
import hashlib,json,os,subprocess,sys,time,ssl,urllib.request,urllib.error
R=Path('/home/jo-operator/jotasks-runner-interface-20261023')
CODE=R/'JoTasks';U=Path('/home/jo-operator/.config/systemd/user')
CFG=Path('/home/jo-operator/.config/jotasks-reference/runner-automatic.json')
UNITS=('jotasks.service','jotasks-control.service')

def run(args):return subprocess.check_output(args,text=True,stderr=subprocess.PIPE,timeout=40)
def health():
    for unit in UNITS:
        assert run(['systemctl','--user','is-active',unit]).strip()=='active'
    for _ in range(20):
        try:
            urllib.request.urlopen('https://127.0.0.1:8782/api/jobs',context=ssl._create_unverified_context(),timeout=2)
        except urllib.error.HTTPError as exc:
            if exc.code==401:return
            raise
        except OSError:time.sleep(.25)
    raise RuntimeError('HEALTH_UNVERIFIED')
def stop():run(['systemctl','--user','stop',*UNITS])
def start():run(['systemctl','--user','daemon-reload']);run(['systemctl','--user','start',*UNITS]);health()
def rollback():
    stop()
    if CFG.exists():CFG.rename(R/('automatic-disabled-'+str(time.time_ns())+'.json'))
    for unit in UNITS:(U/(unit+'.d')/'91-p0-runner-interface.conf').unlink(missing_ok=True)
    start()
    assert '/jotasks-install-20261023/candidate-tasks/' in run(['systemctl','--user','show','jotasks.service','-p','ExecStart'])
    (R/('rollback-interface-'+str(time.time_ns())+'.json')).write_text(json.dumps({'existing_owner_restored':True,'automatic_config_absent':not CFG.exists(),'hardware_action':'NONE'})+'\n')
def switch():
    stop()
    for unit,script in zip(UNITS,('jotasks.py','control.py')):
        path=U/(unit+'.d')/'91-p0-runner-interface.conf'
        with path.open('x') as f:f.write('[Service]\nWorkingDirectory='+str(CODE)+'\nExecStart=\nExecStart=/usr/bin/python3 -u '+str(CODE/script)+(' serve --bind 127.0.0.1' if script=='jotasks.py' else '')+'\n')
        path.chmod(0o600)
    start()
def main():
    assert os.getuid()==1000
    os.umask(0o077)
    if sys.argv[1:]==['--rollback']:rollback();return
    assert sys.argv[1:]==['--install'] and not CFG.exists()
    assert not Path('/home/jo-operator/.config/jotasks-reference/software-acceptance.json').exists()
    release=json.loads(Path('/usr/local/lib/jotasks-runner/release.json').read_text())
    assert run(['git','-C',str(CODE),'rev-parse','HEAD']).strip()==release['owner_head']
    assert not run(['git','-C',str(CODE),'status','--porcelain']).strip()
    backup=Path((R/'backup-current.txt').read_text().strip());manifest=json.loads((backup/'manifest.json').read_text())
    for name,digest in manifest['files'].items():assert hashlib.sha256((backup/name).read_bytes()).hexdigest()==digest
    health()
    try:
        # Actual service rollback rehearsal with automatic acceptance disabled.
        switch();rollback()
        config={'schema':'jotasks-runner-automatic-v1','approved':True,'repository':'jo-reference-owner/jotasks-reference-smoke','parent_sha':'d71e825f868e7e878ef3b00307ede5cd6ce2baaf'}
        with CFG.open('x') as f:json.dump(config,f)
        CFG.chmod(0o600);switch()
        (R/'automatic-installed.json').write_text(json.dumps({'owner_head':release['owner_head'],'single_owner':True,'rollback_rehearsed':True,'pending_tasks_may_resume':True,'hardware_action':'NONE'})+'\n')
    except BaseException:rollback();raise
if __name__=='__main__':main()
