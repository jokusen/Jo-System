"""Build a reviewable pinned package; NEVER installs, starts or grants anything."""
import argparse,hashlib,json,os,re,secrets,shlex,subprocess,sys
from pathlib import Path
CODE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(CODE))
import acceptance_workflow as wf
import ci_profiles,codex_jobs
import upgrade
ROOT_FILES={'daemon.py':'ops/runner/daemon.py','backend.py':'ops/runner/backend.py',
    'isolation.py':'ops/runner/isolation.py','runner_start.py':'runner_start.py',
    'ci_profiles.py':'ci_profiles.py','acceptance_workflow.py':'acceptance_workflow.py',
    'native_runner.py':'ops/runner/native_runner.py',
    'native_systemd.py':'ops/runner/native_systemd.py',
    'native_systemd_worker.py':'ops/runner/native_systemd_worker.py'}

def git(source,*args,raw=False):
    out=subprocess.check_output(['/usr/bin/git','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-C',str(source),*args],timeout=60)
    return out if raw else out.decode().strip()

def bootstrap(script,sha,head):
    # This is the ONLY generated sudo command. Reads one bounded digest-pinned
    # script into a new protected root claim, then execs that ROOT-owned copy.
    stage='/var/lib/jotasks-runner/upgrades/'+head
    code='''import hashlib,os,pathlib,stat
if os.geteuid()!=0 or os.environ.get('SUDO_UID')!='1000':raise PermissionError('LOCAL_ADMIN_REQUIRED')
p=pathlib.Path(SOURCE)
fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
with os.fdopen(fd,'rb') as f:
 s=os.fstat(f.fileno())
 if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>2000000:raise ValueError('BOOTSTRAP_SOURCE')
 raw=f.read(2000001)
if hashlib.sha256(raw).hexdigest()!=DIGEST:raise ValueError('BOOTSTRAP_DIGEST')
root=pathlib.Path('/var/lib/jotasks-runner')
for parent in (pathlib.Path('/var'),pathlib.Path('/var/lib'),root):
 s=parent.lstat()
 if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022:raise ValueError('BOOTSTRAP_PARENT')
up=root/'upgrades';up.mkdir(mode=0o700,exist_ok=True)
s=up.lstat()
if not stat.S_ISDIR(s.st_mode) or s.st_uid!=0 or s.st_mode&0o077:raise ValueError('BOOTSTRAP_AUDIT')
stage=pathlib.Path(STAGE);stage.mkdir(mode=0o700)
fd=os.open(stage/'transaction.py',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
for folder in (stage,up):
 fd=os.open(folder,os.O_DIRECTORY|os.O_NOFOLLOW);os.fsync(fd);os.close(fd)
os.execv('/usr/bin/python3',['/usr/bin/python3','-I',str(stage/'transaction.py'),'--install'])
'''.replace('pathlib.Path(SOURCE)','pathlib.Path('+repr(str(script))+')').replace('!=DIGEST','!='+repr(sha)).replace('pathlib.Path(STAGE)','pathlib.Path('+repr(stage)+')')
    return shlex.join(['sudo','/usr/bin/python3','-I','-c',code])


def admin_install_document(install):
    """Explain the existing attended command without modifying its bytes."""
    return ("# JoControl / JoTasks – lokale Installation\n\n"
            "## Vor dem Start\n\n"
            "Dieses Paket ist noch nicht installiert. Nur verwenden, wenn die konkrete Version geprüft "
            "und zur lokalen Installation freigegeben wurde. Laufende Entwicklungsaufträge zuerst beenden lassen. "
            "Die Installation enthält Sicherung und Rückbauprobe; vorhandene Aufträge und Freigaben bleiben erhalten "
            "(ZERO new grants). JoEnergy und die übrigen geschützten Dienste bleiben unverändert.\n\n"
            "## Schritt für Schritt\n\n"
            "1. Öffne auf jo-operator als normaler Benutzer ein Terminal (Strg + Alt + T). "
            "Wenn Kate nicht startet, öffne diese Datei mit einem anderen Texteditor oder zeige sie mit cat im Terminal an.\n"
            "2. Kopiere ausschließlich den folgenden Befehlsblock vollständig: ab sudo /usr/bin/python3 -I -c "
            "bis zum abschließenden Hochkomma. Die drei Backticks, Überschriften und Erklärungen NICHT mitkopieren. "
            "Keine Zeile auslassen und keine Hochkommas verändern.\n"
            "3. Füge den gesamten Block im Terminal mit Strg + Umschalt + V ein und drücke Enter, "
            "falls der Befehl noch nicht gestartet wurde. Bei einer mehrzeiligen Eingabe ist eine "
            "Fortsetzungsanzeige bis zum abschließenden Hochkomma normal.\n"
            "4. Falls sudo nach dem Passwort fragt: dein lokales Passwort eingeben und Enter drücken. "
            "Dabei werden keine Zeichen angezeigt. Passwort niemals in den Chat kopieren.\n\n"
            "**BEGINN DES ZU KOPIERENDEN BEFEHLS**\n\n"
            "```sh\n"+install+"\n```\n\n"
            "**ENDE DES ZU KOPIERENDEN BEFEHLS**\n\n"
            "## Ergebnis\n\n"
            "5. Ein erfolgreicher Abschluss meldet INSTALLED_NO_NEW_APPROVALS "
            "(bei einer Erstinstallation INSTALLED_TWO_FRESH_APPROVALS). "
            "Bei einer Fehlermeldung oder unklarem Ausgang nicht erneut starten, "
            "sondern die Ausgabe ohne Zugangsdaten zur Prüfung melden. "
            "Keine Dateien, Sperren oder Sicherungen löschen.\n"
            "6. Nach dem Update den installierten Versionsstand und die Dienste prüfen lassen. "
            "Ein zuvor fehlgeschlagener Auftrag wird dadurch nicht automatisch wieder aufgenommen; "
            "die Wiederaufnahme muss separat geprüft werden.\n")


def current_pr_base(head,number,expected_base=None):
    # Read the candidate once when preparing the offline package. The
    # root-owned immutable transaction checks PR, SHA and base again later.
    if type(number) is not int or not 1<=number<=999999999:
        raise ValueError('TARGET_PR_INVALID')
    try:
        response=subprocess.run(['/usr/bin/gh','api','--hostname','github.com',
            f'repos/jo-reference-owner/JoTasks/pulls/{number}'],text=True,capture_output=True,
            check=False,timeout=25)
        if response.returncode!=0:raise ValueError('TARGET_PR_UNREADABLE')
        pr=json.loads(response.stdout)
        base=pr['base']['sha']
        if (pr['number']!=number or pr['state']!='open' or pr['draft'] is not True
                or pr['head']['sha']!=head
                or pr['head']['repo']['full_name']!='jo-reference-owner/JoTasks'
                or pr['base']['repo']['full_name']!='jo-reference-owner/JoTasks'
                or type(base) is not str or not re.fullmatch('[0-9a-f]{40}',base)
                or expected_base is not None and expected_base!=base):
            raise ValueError('TARGET_PR_HEAD_OR_BASE_CHANGED')
        return base
    except (OSError,subprocess.TimeoutExpired,json.JSONDecodeError,KeyError,
            TypeError,AttributeError) as exc:
        raise ValueError('TARGET_PR_UNAVAILABLE') from exc


def build(code,out,fixture,previous,previous_owner_source=None,
          *,target_pr_number=None,target_pr_base_sha=None):
    code=Path(code);out=Path(out);fixture=Path(fixture)
    head=git(code,'rev-parse','HEAD')
    if git(code,'status','--porcelain'):raise ValueError('CLEAN_COMMIT_REQUIRED')
    parent=git(fixture,'rev-parse','HEAD')
    if git(fixture,'status','--porcelain'):raise ValueError('CLEAN_FIXTURE_REQUIRED')
    if codex_jobs._snapshot(fixture,parent,wf.MANAGED)[4] is None:raise ValueError('EXACT_FIXTURE_WORKFLOW_REQUIRED')
    profile=ci_profiles.Profile('repeatable-smoke-v1',wf.REPOSITORY,wf.REPOSITORY_ID,'ci-repeatable-v1',parent,
        hashlib.sha256(wf.content(wf.MANAGED).encode()).hexdigest(),wf.MANAGED_LABEL,'smoke-answer42-v1').validate()
    previous_raw=Path(previous).read_bytes()
    previous_data=json.loads(previous_raw)
    previous_owner=previous_data.get('owner_head')
    if type(previous_owner) is not str or not re.fullmatch('[0-9a-f]{40}',previous_owner):
        raise ValueError('WRONG_PREVIOUS_RELEASE')
    managed=previous_owner!=upgrade.OLD_HEAD
    if managed:
        # A managed release is detected from root's actual installed manifest,
        # never inferred from a hardcoded historical predecessor.
        if (set(previous_data)!={'owner_head','files','hardware_action'}
                or previous_data['hardware_action']!='NONE'
                or type(previous_data['files']) is not dict):
            raise ValueError('MANAGED_RELEASE_SCHEMA_CHANGED')
        upgrade.managed_predecessor(dict(schema='jotasks-managed-upgrade-v1',
            upgrade_from_managed=True,previous_owner_head=previous_owner,head=head))
        upgrade.managed_target(dict(target_pr_number=target_pr_number,
                                    target_pr_base_sha=target_pr_base_sha))
    elif target_pr_number is not None or target_pr_base_sha is not None:
        raise ValueError('LEGACY_TARGET_POLICY')
    old_tree_sha256=None
    # A managed-to-managed upgrade must preserve the installed frozen runner
    # profile and all existing grants. Never regenerate previously issued grants.
    if managed:
        previous_profile=Path(previous).parent/'profiles.json'
        current=json.loads(previous_profile.read_bytes())
        if current!={'schema':ci_profiles.SCHEMA,'profiles':[profile.value()]}:
            raise ValueError('CURRENT_MANAGED_PROFILE_MISMATCH')
        pinned_owner=Path(previous_owner_source) if previous_owner_source is not None else Path('/opt/jotasks-managed/releases')/previous_owner
        # The optional source argument exists for scratch-fixture tests only;
        # the generated root transaction validates this against the sealed
        # installed /opt root-owned release, never a caller-selected path.
        old_tree_sha256=upgrade.managed_release_digest(pinned_owner,
            uid=os.geteuid() if previous_owner_source is not None else 0)
    package=out/('delivery-'+head);package.mkdir(mode=0o700)
    files={}
    def add(name,raw):
        p=package/'payload'/name;p.parent.mkdir(parents=True,exist_ok=True)
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
        with os.fdopen(fd,'wb') as f:f.write(raw)
        files[name]=dict(source=str(p),size=len(raw),sha256=hashlib.sha256(raw).hexdigest())
    for row in git(code,'ls-tree','-r','HEAD').splitlines():
        match=re.fullmatch(r'(100644|100755) blob ([0-9a-f]{40})\t(.+)',row)
        if not match:raise ValueError('REGULAR_TRACKED_SOURCE_ONLY')
        name=match[3]
        if Path(name).is_absolute() or '..' in Path(name).parts:raise ValueError('TRACKED_PATH')
        raw=git(code,'cat-file','blob',match[2],raw=True)
        add('owner/'+name,raw)
    for target,path in ROOT_FILES.items():add('root/'+target,git(code,'show','HEAD:'+path,raw=True))
    add('root/profiles.json',json.dumps(dict(schema=ci_profiles.SCHEMA,profiles=[profile.value()]),sort_keys=True).encode())
    bundle=package/'fixture.bundle'
    subprocess.run(['/usr/bin/git','-C',str(fixture),'bundle','create',str(bundle),'HEAD'],check=True,timeout=60)
    add('fixture.bundle',bundle.read_bytes());bundle.unlink()
    manifest=dict(schema='jotasks-managed-upgrade-v1',head=head,
        upgrade_from_managed=managed,previous_owner_head=previous_owner,
        previous_owner_tree_sha256=old_tree_sha256,
        target_pr_number=target_pr_number if managed else 44,
        target_pr_base_sha=target_pr_base_sha if managed else None,
        previous_release_sha256=hashlib.sha256(previous_raw).hexdigest(),
        profile=profile.value(),profile_sha256=profile.fingerprint,
        files=files,hardware_action='NONE')
    script=package/'transaction.py'
    source=git(code,'show','HEAD:ops/runner/upgrade.py',raw=True).decode()
    script.write_text(source+'\nif __name__=="__main__":main('+repr(manifest)+')\n');script.chmod(0o500)
    sha=hashlib.sha256(script.read_bytes()).hexdigest()
    install=bootstrap(script,sha,head)
    rollback=shlex.join(['sudo','/usr/bin/python3','-I','/var/lib/jotasks-runner/upgrades/'+head+'/transaction.py','--rollback'])
    requests=[] if managed else [secrets.token_hex(16) for _ in range(2)]
    acceptance=[] if managed else [
        shlex.join(['/usr/bin/python3','-I','/opt/jotasks-managed/owner/ops/runner/accept_repeatable.py',
                    '--owner-head',head,'--request-id',request]) for request in requests]
    texts={
        'ADMIN_INSTALL.md':admin_install_document(install),
        'ADMIN_ROLLBACK.md':'# Operator rollback\n\nRecovery-only rollback supports interrupted install/rehearsal/failure phases. Stops admission; requires positive cleanup and verified backups. Never restores an old DB, deletes a claim or creates fresh grants. Uncertain cleanup retains new code and blocks restoration; retry the same recovery command after cleanup is positively resolved.\n\n```sh\n'+rollback+'\n```\n',
        'ACCEPTANCE.md':('# Existing approvals are retained; no new grant is issued\n\nManaged-to-managed upgrade only: follow separate operator approval, genuine browser acceptance and cost gates. Never replay an expired or consumed grant.\n' if managed else '# Two serial harmless tasks after successful approved install\n\nUses the installed JoControl queue/snapshot backend, not a browser login. Each command waits for its real CI and cleanup before the next. No automatic rerun on timeout.\n\n```sh\n'+'\n'.join(acceptance)+'\n```\n')}
    for name,text in texts.items():(package/name).write_text(text)
    (package/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    hashes={str(p.relative_to(package)):hashlib.sha256(p.read_bytes()).hexdigest() for p in package.rglob('*') if p.is_file()}
    (package/'SHA256SUMS.json').write_text(json.dumps(hashes,indent=2)+'\n')
    return dict(package=str(package),head=head,transaction_sha256=sha,install_document_sha256=hashes['ADMIN_INSTALL.md'],fixture_head=parent,runner_registered=False,installed=False)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--fixture-source',required=True,type=Path)
    p.add_argument('--target-pr',type=int)
    p.add_argument('--target-base-sha')
    a=p.parse_args()
    os.umask(0o077)
    # A managed upgrade only needs the PR number; discover and pin the
    # exact candidate base via read-only authenticated GitHub metadata.
    head=git(CODE,'rev-parse','HEAD')
    base=current_pr_base(head,a.target_pr,a.target_base_sha) if a.target_pr else None
    print(json.dumps(build(CODE,a.output,a.fixture_source,
                           Path('/usr/local/lib/jotasks-runner/release.json'),
                           target_pr_number=a.target_pr,target_pr_base_sha=base)))
if __name__=='__main__':main()
