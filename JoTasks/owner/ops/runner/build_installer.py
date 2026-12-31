"""Produce one digest-pinned local installer for a clean delivered owner head."""
from pathlib import Path
import hashlib,json,subprocess
CODE=Path(__file__).resolve().parents[2]
OUT=CODE.parent
head=subprocess.check_output(['git','-C',str(CODE),'rev-parse','HEAD'],text=True).strip()
if subprocess.check_output(['git','-C',str(CODE),'status','--porcelain'],text=True).strip():raise SystemExit('CLEAN_COMMIT_REQUIRED')
files={name:CODE/'ops/runner'/name for name in ('daemon.py','backend.py','isolation.py','native_runner.py','native_systemd.py','native_systemd_worker.py','activate.py','backup.py','jotasks-runner.service','jotasks-runner.socket')}
files['runner_start.py']=CODE/'runner_start.py'
files['runner.tar.gz']=Path('/home/jo-operator/jotasks-install-20261023/runner.tar.gz')
files['tar-compat']=Path('/home/jo-operator/jotasks-install-20261023/tar-compat')
manifest={name:{'source':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'size':p.stat().st_size} for name,p in files.items()}
release={'owner_head':head,'files':manifest,'hardware_action':'NONE'}
script='''#!/usr/bin/python3
"""One local sudo transaction; fixed root endpoint, no sudoers/polkit grant."""
import hashlib,json,os,shutil,stat,subprocess,sys
from pathlib import Path
RELEASE=RELEASE_LITERAL
DEST=Path('/usr/local/lib/jotasks-runner')
UNIT=Path('/etc/systemd/system/jotasks-runner.service')
SOCKET_UNIT=Path('/etc/systemd/system/jotasks-runner.socket')
def read(item):
 fd=os.open(item['source'],os.O_RDONLY|os.O_NOFOLLOW)
 with os.fdopen(fd,'rb') as f:
  st=os.fstat(f.fileno())
  if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size!=item['size'] or st.st_size>240000000:raise ValueError('SOURCE_METADATA')
  data=f.read()
 if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('SOURCE_DIGEST')
 return data
def command(args):subprocess.run(args,check=True,timeout=180,env={'PATH':'/usr/bin:/bin','HOME':'/root','LANG':'C.UTF-8'})
def userrun(script,argument=None):
 def drop():os.setgroups([]);os.setgid(1000);os.setuid(1000)
 subprocess.run(['/usr/bin/python3','-I',str(DEST/script)]+([argument] if argument else []),check=True,timeout=180,preexec_fn=drop,
  env={'PATH':'/usr/bin:/bin','HOME':'/home/jo-operator','XDG_RUNTIME_DIR':'/run/user/1000','DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus','PYTHONDONTWRITEBYTECODE':'1'})
def rollback():
 # Partial copying cannot have started a runner or touched the owner. Only a
 # durable activation marker permits invoking the UID1000 deployment rollback.
 if UNIT.exists() or SOCKET_UNIT.exists():
  subprocess.run(['/usr/bin/systemctl','stop','jotasks-runner.socket','jotasks-runner.service'],check=False,timeout=120)
  for name,path in (('jotasks-runner.socket',SOCKET_UNIT),('jotasks-runner.service',UNIT)):
   if path.exists():subprocess.run(['/usr/bin/systemctl','disable',name],check=False,timeout=30)
   inactive=subprocess.run(['/usr/bin/systemctl','is-active',name],stdout=subprocess.DEVNULL,timeout=10)
   if inactive.returncode not in (3,4):raise RuntimeError('ROLLBACK_STOP_UNCONFIRMED_CODE_RETAINED')
 for journal in Path('/var/lib/jotasks-runner').glob('*.json'):
  if json.loads(journal.read_text())['phase']!='CLEANED':raise RuntimeError('ROLLBACK_REMOTE_CLEANUP_UNCONFIRMED_CODE_RETAINED')
 native=Path('/var/lib/jotasks-runner/native-turns')
 if native.exists():
  for journal in native.iterdir():
   if journal.suffix!='.json' or json.loads(journal.read_text())['phase'] not in ('COMPLETE_CLEANED','FAILED_CLEANED'):raise RuntimeError('ROLLBACK_NATIVE_CLEANUP_UNCONFIRMED_CODE_RETAINED')
 if DEST.exists():
  assert not DEST.is_symlink() and DEST.stat().st_uid==0
  if (DEST/'activation-started').exists():userrun('activate.py','--rollback')
 for path in (UNIT,SOCKET_UNIT):
  if path.exists():path.unlink()
 command(['/usr/bin/systemctl','daemon-reload'])
 if DEST.exists():shutil.rmtree(DEST)
 print('ROLLBACK_COMPLETE_CAPABILITY_AUDIT_RETAINED')
def verify_previous_installation():
 assert not DEST.is_symlink() and DEST.stat().st_uid==0
 previous=json.loads((DEST/'release.json').read_text())
 if previous['owner_head']!='6e0b16736f1f7d59251ffff361e270dafccf10e4':raise ValueError('UNEXPECTED_REPAIR_BASE')
 for name,item in previous['files'].items():
  path=DEST/name
  if path.is_symlink() or path.stat().st_uid!=0 or hashlib.sha256(path.read_bytes()).hexdigest()!=item['sha256']:raise ValueError('CHANGED_REPAIR_BASE')

def main():
 os.umask(0o077)
 assert sys.argv[1:] in (['--check'],['--install'],['--rollback'],['--repair'])
 if sys.argv[1:]==['--check']:
  for item in RELEASE['files'].values():read(item)
  if DEST.exists():verify_previous_installation()
  else:assert not UNIT.exists() and not SOCKET_UNIT.exists()
  print('CHECK_OK_NO_ROOT_CHANGE_NO_RUNNER_NO_JOB');return
 assert os.geteuid()==0 and os.environ.get('SUDO_UID')=='1000'
 if sys.argv[1:]==['--rollback']:rollback();return
 if sys.argv[1:]==['--repair']:
  verify_previous_installation()
  for item in RELEASE['files'].values():read(item)
  rollback()
 assert not DEST.exists() and not UNIT.exists() and not SOCKET_UNIT.exists()
 for item in RELEASE['files'].values():read(item)
 for parent in (Path('/usr/local'),Path('/usr/local/lib'),UNIT.parent):
  st=parent.lstat();assert stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022
 DEST.mkdir(mode=0o755)
 # mkdir modes are filtered by umask077: explicitly restore traversal for
 # the unprivileged helpers and DynamicUsers; writes remain root-only.
 DEST.chmod(0o755)
 try:
  for name,item in RELEASE['files'].items():
   path=DEST/name
   with path.open('xb') as f:f.write(read(item));f.flush();os.fsync(f.fileno())
   path.chmod(0o555 if name=='tar-compat' else 0o644)
  (DEST/'release.json').write_text(json.dumps(RELEASE,indent=2));(DEST/'release.json').chmod(0o644)
  for path in (UNIT,SOCKET_UNIT):
   with path.open('x') as f:f.write((DEST/path.name).read_text());f.flush();os.fsync(f.fileno())
   path.chmod(0o644)
  command(['/usr/bin/systemd-analyze','verify',str(UNIT),str(SOCKET_UNIT)])
  command(['/usr/bin/systemctl','daemon-reload'])
  command(['/usr/bin/systemctl','enable','--now','jotasks-runner.socket','jotasks-runner.service'])
  command(['/usr/bin/systemctl','is-active','jotasks-runner.socket','jotasks-runner.service'])
  userrun('backup.py')
  with (DEST/'activation-started').open('x') as marker:
   marker.write('OWNER_SWITCH_MAY_HAVE_STARTED\\n');marker.flush();os.fsync(marker.fileno())
  directory=os.open(DEST,os.O_DIRECTORY)
  try:os.fsync(directory)
  finally:os.close(directory)
  userrun('activate.py','--install')
  print('FIXED_AUTOMATIC_INTERFACE_INSTALLED_ADMITTED_TASKS_MAY_RESUME')
 except BaseException:
  rollback();raise
if __name__=='__main__':main()
'''.replace('RELEASE_LITERAL',repr(release))
path=OUT/('install-fixed-runner-'+head[:12]+'.py')
with path.open('x') as f:f.write(script)
path.chmod(0o700)
print(json.dumps({'installer':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'owner_head':head}))
