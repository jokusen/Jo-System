"""Filesystem transactions in private scratch only; no host root/service calls."""
import hashlib,importlib.util,json,os,sys,tempfile,unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'ops/runner'))
import upgrade

class UpgradeGuards(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
    def test_source_bytes_reject_digest_size_mode_symlink_and_special_file(self):
        p=self.root/'file';p.write_bytes(b'payload');p.chmod(0o600)
        item=dict(source=str(p),sha256=hashlib.sha256(b'payload').hexdigest(),size=7)
        self.assertEqual(upgrade.source_bytes(item),b'payload')
        for bad in [item|dict(sha256='f'*64),item|dict(size=8),item|dict(size=True)]:
            with self.assertRaises(ValueError):upgrade.source_bytes(bad)
        q=self.root/'link';q.symlink_to(p)
        with self.assertRaises(OSError):upgrade.source_bytes(item|dict(source=str(q)))
        fifo=self.root/'fifo';os.mkfifo(fifo)
        with self.assertRaises(ValueError):upgrade.source_bytes(item|dict(source=str(fifo)))
    def test_protected_path_rejects_symlink_and_world_writable_parent(self):
        path=self.root/'safe';path.mkdir(mode=0o700);upgrade.protected(path,os.getuid(),self.root)
        path.chmod(0o777)
        with self.assertRaises(ValueError):upgrade.protected(path,os.getuid(),self.root)
        path.chmod(0o700);q=self.root/'alias';q.symlink_to(path)
        with self.assertRaises(ValueError):upgrade.protected(q,os.getuid(),self.root)
    def test_claims_never_reset_and_uncertainty_blocks_upgrade(self):
        state=self.root/'claims';state.mkdir(mode=0o700)
        p=state/('a'*32+'.json');p.write_text(json.dumps(dict(phase='CLEANED')));p.chmod(0o600)
        before=p.read_bytes();upgrade.idle_claims(state,os.getuid());self.assertEqual(before,p.read_bytes())
        p.write_text(json.dumps(dict(phase='REGISTERED')))
        with self.assertRaises(ValueError):upgrade.idle_claims(state,os.getuid())
        p.write_text(json.dumps(dict(phase='CLEANED')));(state/'crash.tmp').write_text('unknown')
        with self.assertRaises(ValueError):upgrade.idle_claims(state,os.getuid())
    def test_atomic_replace_preserves_mode_and_fsyncs(self):
        p=self.root/'config';upgrade.atomic(p,b'old',os.getuid(),0o600)
        upgrade.atomic(p,b'new',os.getuid(),0o600)
        self.assertEqual(p.read_bytes(),b'new');self.assertEqual(p.stat().st_mode&0o777,0o600)
        q=self.root/'alias';q.symlink_to(p)
        with self.assertRaises(ValueError):upgrade.atomic(q,b'evil',os.getuid(),0o600)
        self.assertEqual(p.read_bytes(),b'new')
    def test_sqlite_backup_restores_to_scratch_never_overwrites_live_database(self):
        import sqlite3
        source=self.root/'jobs.sqlite3'
        with closing(sqlite3.connect(source)) as c, c:c.execute('CREATE TABLE jobs(id INTEGER)');c.execute('INSERT INTO jobs VALUES(1)')
        dest=self.root/'backup';dest.mkdir(mode=0o700)
        result=upgrade.backup_sqlite(source,dest)
        self.assertEqual(result['jobs'],1)
        with closing(sqlite3.connect(source)) as c, c:c.execute('INSERT INTO jobs VALUES(2)')
        self.assertEqual(upgrade.backup_sqlite_check(dest)['jobs'],1)
        with closing(sqlite3.connect(source)) as c, c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],2)
        (dest/'restored.sqlite3').write_bytes(b'corrupted')
        with self.assertRaises(Exception):upgrade.backup_sqlite_check(dest)

class ActualHealthHTTP(unittest.TestCase):
    def setUp(self):
        import http.server,threading,urllib.request
        self.paths=[];self.status=401
        outer=self
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.paths.append(self.path)
                code=outer.status if self.path in ('/api/jobs','/api/jotasks') else 404
                self.send_response(code);self.end_headers()
            def log_message(self,*args):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever);thread.start()
        self.addCleanup(thread.join);self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        original=urllib.request.urlopen
        def local_transport(url,**kwargs):
            from urllib.parse import urlsplit
            # Only transport/TLS is redirected. Real HTTP errors reach health().
            return original('http://127.0.0.1:'+str(server.server_port)+urlsplit(url).path,timeout=2)
        p=patch.object(urllib.request,'urlopen',side_effect=local_transport);p.start();self.addCleanup(p.stop)
        def ctl(*args):return 'active' if args[0]=='is-active' else '/expected/jotasks.py'
        p=patch.object(upgrade,'userctl',side_effect=ctl);p.start();self.addCleanup(p.stop)
    def test_health_uses_existing_jocontrol_route_and_requires_both_auth_guards(self):
        upgrade.health(Path('/expected'))
        self.assertEqual(self.paths,['/api/jobs','/api/jotasks'])
    def test_health_rejects_public_api_and_non_auth_errors(self):
        for status in (200,403,404,503):
            with self.subTest(status=status):
                self.status=status
                with self.assertRaises(ValueError):upgrade.health(Path('/expected'))

class TransactionFlow(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.home=self.root/'home';self.cfg=self.home/'cfg';self.data=self.home/'data';self.install=self.root/'install';self.state=self.root/'state';self.opt=self.root/'opt/managed'
        for d in (self.cfg,self.data/'software-acceptance',self.install,self.state,self.opt.parent):d.mkdir(parents=True,mode=0o700)
        p=patch.multiple(upgrade,HOME=self.home,CFG=self.cfg,DATA=self.data,INSTALL=self.install,STATE=self.state,OPT=self.opt);p.start();self.addCleanup(p.stop)
        self.old=dict(schema='jotasks-runner-automatic-v1',approved=True,repository='jo-reference-owner/jotasks-reference-smoke',parent_sha='d71e825f868e7e878ef3b00307ede5cd6ce2baaf')
        (self.cfg/'runner-automatic.json').write_text(json.dumps(self.old));(self.cfg/'runner-automatic.json').chmod(0o600)
        for unit in upgrade.USER_UNITS:(self.home/'.config/systemd/user'/(unit+'.d')).mkdir(parents=True)
        for n in ['runner.tar.gz','tar-compat','jotasks-runner.service','jotasks-runner.socket','release.json']:(self.install/n).write_bytes(b'old '+n.encode())
        self.head='e'*40;self.stage=self.state/'upgrades'/self.head;self.stage.mkdir(parents=True,mode=0o700)
        p=self.root/'payload';p.write_bytes(b'payload')
        item=dict(source=str(p),size=7,sha256=upgrade.digest(b'payload'))
        from test_ci_profiles import profile as make_profile
        profile=make_profile()
        self.m=dict(head=self.head,profile=profile.value(),profile_sha256=profile.fingerprint,files={n:item for n in ['owner/jotasks.py','owner/control.py','owner/ops/runner/upgrade.py','root/daemon.py','fixture.bundle']})
        self.tx=upgrade.Transaction(self.m,self.stage);self.events=[]
        def record(*args,**kwargs):
            self.events.append(args)
            if args and args[0]=='show':return 'ActiveState=inactive' if args[1].endswith('.socket') else 'MainPID=0\nActiveState=inactive'
            return ''
        protected=upgrade.protected
        def safe(path,uid=0,stop=Path('/')):return protected(path,os.getuid(),self.root)
        def command(args,**kwargs):
            self.events.append(tuple(args))
            if 'clone' in args:Path(args[-1]).mkdir(mode=0o700)
            return ''
        for target,value in [('protected',safe),('verify_previous',lambda m:None),('pending_software',lambda:None),('fresh_remote',lambda m,**kw:None),('protected_services',lambda:{'protected':'same'}),('userctl',record),('rootctl',record),('command',command),('git',lambda *a:'b'*40),('backup_user',lambda *a:dict(restore_verified=True,sqlite=dict(restore_verified=True))),('health',self.health)]:
            p=patch.object(upgrade,target,value);p.start();self.addCleanup(p.stop)
        self.tx.idle=lambda **kw:upgrade.idle_claims(self.state,os.getuid())
        self.observed=[]
    def health(self,path):
        self.observed.append((str(path),json.loads((self.cfg/'runner-automatic.json').read_text())['schema'],json.loads((self.cfg/'ci-approvals.json').read_text())['approvals'] if (self.cfg/'ci-approvals.json').exists() else None))
    def test_real_filesystem_switch_rehearsal_new_grants_and_rollback_retain_claims_data(self):
        self.tx.install()
        self.assertEqual([x[1] for x in self.observed],['jotasks-runner-automatic-v1','jotasks-runner-automatic-v2','jotasks-runner-automatic-v1','jotasks-runner-automatic-v2'])
        self.assertIsNone(self.observed[0][2]);self.assertEqual(self.observed[1][2],[]);self.assertEqual(len(self.observed[-1][2]),2)
        grants=self.observed[-1][2];self.assertNotEqual(grants[0]['grant_id'],grants[1]['grant_id'])
        import ci_profiles,time
        self.assertEqual(ci_profiles.approvals(self.cfg/'ci-approvals.json',ci_profiles.Profile.parse(self.m['profile']),int(time.time())),grants)
        self.assertTrue(self.tx.alias.is_symlink())
        claim=self.state/('a'*32+'.json');claim.write_text(json.dumps(dict(phase='CLEANED',grant_id=grants[0]['grant_id'])));claim.chmod(0o600)
        database=self.data/'jobs.sqlite3';database.write_bytes(b'NEW_JOBS_MUST_SURVIVE')
        before=claim.read_bytes();self.tx.restore('operator')
        self.assertEqual(database.read_bytes(),b'NEW_JOBS_MUST_SURVIVE');self.assertEqual(claim.read_bytes(),before)
        self.assertEqual(json.loads((self.cfg/'runner-automatic.json').read_text()),self.old)
        self.assertFalse(self.tx.alias.exists())
        self.assertTrue(list(self.cfg.glob('ci-approvals-retired-*.json')))
        self.assertFalse(any('johome-app.service' in args or 'joenergy-dashboard.service' in args or 'jo-reference-optional.service' in args for args in self.events))
        with self.assertRaises(ValueError):self.tx.install()
    def test_uncertain_cleanup_keeps_new_code_and_blocks_restoration(self):
        self.tx.install();claim=self.state/('a'*32+'.json');claim.write_text(json.dumps(dict(phase='CLEANUP_INTENT')));claim.chmod(0o600)
        with self.assertRaises(ValueError):self.tx.restore('blocked')
        self.assertTrue(self.tx.alias.is_symlink());self.assertEqual((self.install/'daemon.py').read_bytes(),b'payload')
        self.assertEqual(json.loads(claim.read_text())['phase'],'CLEANUP_INTENT')
    def test_partial_upgrade_error_restores_old_owner(self):
        original=self.tx.root_candidate
        def fail(cycle):original(cycle);raise RuntimeError('crash after root switch before alias')
        self.tx.root_candidate=fail
        with self.assertRaises(RuntimeError):self.tx.install()
        self.assertEqual((self.install/'release.json').read_bytes(),b'old release.json')
        self.assertEqual(json.loads((self.cfg/'runner-automatic.json').read_text()),self.old)
    def test_missing_opt_parent_installs_with_private_umask_and_retains_old_audit(self):
        # jo-operator has no /opt. The previous fixture silently precreated it.
        # Failure to create the trusted fixed parent must block this acceptance.
        self.opt.parent.rmdir()
        old_stage=self.state/'upgrades'/('d'*40);old_stage.mkdir(mode=0o700)
        old_record=old_stage/'state.json';old_record.write_bytes(b'FAILED_AUDIT_MUST_SURVIVE')
        before=os.umask(0o077)
        try:self.tx.install()
        finally:os.umask(before)
        self.assertEqual(self.opt.parent.stat().st_mode&0o777,0o755)
        self.assertTrue(self.tx.alias.is_symlink())
        self.assertEqual(json.loads(self.tx.record.read_text())['phase'],'INSTALLED_TWO_FRESH_APPROVALS')
        self.assertEqual(len(self.observed[-1][2]),2)
        self.assertEqual(old_record.read_bytes(),b'FAILED_AUDIT_MUST_SURVIVE')
    def test_unsafe_opt_parent_blocks_before_stopping_services_without_repair(self):
        self.opt.parent.chmod(0o777)
        with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[])
        self.assertEqual(self.opt.parent.stat().st_mode&0o777,0o777)
        self.assertFalse(self.tx.record.exists())
    def test_symlink_opt_parent_blocks_before_stopping_services_without_following(self):
        self.opt.parent.rmdir();outside=self.root/'outside';outside.mkdir(mode=0o700)
        self.opt.parent.symlink_to(outside)
        with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[])
        self.assertEqual(list(outside.iterdir()),[])
        self.assertFalse(self.tx.record.exists())
    def test_existing_auth_failure_blocks_before_service_stop_or_backup(self):
        with patch.object(upgrade,'health',side_effect=ValueError('AUTH_HEALTH_FAILED')):
            with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[])
        self.assertFalse(self.tx.record.exists())
        self.assertFalse(self.tx.previous.exists())
    def test_new_head_after_rollback_retains_release_source_audits_db_and_claims(self):
        # Mirrors d40 rollback: old root code active, no alias/dropin/grants,
        # retained release and managed-source. Never delete old audit or source.
        self.tx.install();self.tx.restore('operator')
        original_release=(self.tx.owner/'jotasks.py').read_bytes()
        old_record=self.tx.record.read_bytes()
        source=self.data/'software-acceptance/managed-source';(source/'keep').write_bytes(b'RETAIN_SOURCE')
        claim=self.state/('a'*32+'.json');claim.write_text(json.dumps(dict(phase='CLEANED')));claim.chmod(0o600)
        db=self.data/'jobs.sqlite3';db.write_bytes(b'KEEP_LIVE_DB')
        head='c'*40;stage=self.state/'upgrades'/head;stage.mkdir(mode=0o700)
        newer=upgrade.Transaction(self.m|dict(head=head),stage)
        newer.idle=lambda **kw:upgrade.idle_claims(self.state,os.getuid())
        with patch.object(upgrade,'git',side_effect=lambda p,*a:'' if a[0]=='status' else 'b'*40):newer.install()
        self.assertEqual((self.tx.owner/'jotasks.py').read_bytes(),original_release)
        self.assertEqual(self.tx.record.read_bytes(),old_record)
        self.assertEqual((source.with_name('managed-source-retained-'+head)/'keep').read_bytes(),b'RETAIN_SOURCE')
        self.assertFalse((source/'keep').exists())
        self.assertEqual(db.read_bytes(),b'KEEP_LIVE_DB')
        self.assertEqual(json.loads(claim.read_text()),dict(phase='CLEANED'))
        self.assertEqual(newer.alias.readlink(),newer.owner)
        self.assertEqual(json.loads(newer.record.read_text())['phase'],'INSTALLED_TWO_FRESH_APPROVALS')
    def test_dirty_retained_source_blocks_before_stopping_services(self):
        source=self.data/'software-acceptance/managed-source';source.mkdir(mode=0o700)
        (source/'keep').write_bytes(b'UNRECOGNIZED_WORK')
        with patch.object(upgrade,'git',side_effect=lambda p,*a:' M keep' if a[0]=='status' else 'b'*40):
            with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[])
        self.assertEqual((source/'keep').read_bytes(),b'UNRECOGNIZED_WORK')
    def test_retained_root_unknown_entry_alias_or_symlink_release_blocks_before_stop(self):
        self.opt.mkdir(mode=0o755);releases=self.opt/'releases';releases.mkdir(mode=0o755)
        outside=self.root/'outside';outside.mkdir(mode=0o700)
        for kind in ('unknown','alias','release-symlink'):
            with self.subTest(kind=kind):
                entry=self.opt/('owner' if kind=='alias' else 'unknown') if kind!='release-symlink' else releases/('d'*40)
                if kind=='unknown':entry.write_bytes(b'RETAIN_UNKNOWN')
                else:entry.symlink_to(outside)
                try:
                    with self.assertRaises(ValueError):self.tx.install()
                    self.assertEqual(self.events,[]);self.assertFalse(self.tx.record.exists())
                    self.assertTrue(entry.exists());self.assertEqual(list(outside.iterdir()),[])
                finally:entry.unlink()
    def test_retained_source_symlink_or_wrong_head_never_archived_or_started(self):
        source=self.data/'software-acceptance/managed-source';outside=self.root/'outside';outside.mkdir(mode=0o700)
        source.symlink_to(outside)
        with self.assertRaises(ValueError):self.tx.install()
        self.assertTrue(source.is_symlink());source.unlink();source.mkdir(mode=0o700)
        with patch.object(upgrade,'git',return_value='f'*40):
            with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[]);self.assertEqual(list(outside.iterdir()),[])
        self.assertFalse(source.with_name('managed-source-retained-'+self.head).exists())
    def test_retained_source_archive_collision_preserves_both_before_service_stop(self):
        source=self.data/'software-acceptance/managed-source';source.mkdir(mode=0o700)
        archive=source.with_name('managed-source-retained-'+self.head);archive.mkdir(mode=0o700)
        (archive/'keep').write_bytes(b'RETAIN_ARCHIVE')
        with patch.object(upgrade,'git',side_effect=lambda p,*a:'' if a[0]=='status' else 'b'*40):
            with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.events,[]);self.assertTrue(source.is_dir())
        self.assertEqual((archive/'keep').read_bytes(),b'RETAIN_ARCHIVE')

class BuilderSafety(unittest.TestCase):
    def test_pinned_bootstrap_is_valid_python_and_unprivileged_invocation_cannot_mutate(self):
        import shlex,subprocess
        import build_upgrade
        cmd=build_upgrade.bootstrap(Path('/home/operator/package/transaction.py'),'f'*64,'e'*40)
        args=shlex.split(cmd);self.assertEqual(args[:4],['sudo','/usr/bin/python3','-I','-c'])
        compile(args[4],'pinned-bootstrap','exec')
        result=subprocess.run(['/usr/bin/python3','-I','-c',args[4]],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0);self.assertIn('LOCAL_ADMIN_REQUIRED',result.stderr)
    def test_install_document_has_exact_copy_boundaries_and_no_command_changes(self):
        import build_upgrade
        # A harmless multiline placeholder; no installation or shell execution.
        cmd="example multiline command 'first line\nlast line\n'"
        doc=build_upgrade.admin_install_document(cmd)
        self.assertEqual(doc.count("```sh\n"),1)
        self.assertEqual(doc.split("```sh\n",1)[1].split("\n```",1)[0],cmd)
        for marker in ("BEGINN DES ZU KOPIERENDEN BEFEHLS","ENDE DES ZU KOPIERENDEN BEFEHLS",
                       "abschließenden Hochkomma","NICHT mitkopieren","Strg + Umschalt + V",
                       "keine Zeichen angezeigt","INSTALLED_NO_NEW_APPROVALS",
                       "nicht erneut starten","nicht automatisch wieder aufgenommen","ZERO new grants"):
            self.assertIn(marker,doc)

    def test_complete_payload_keeps_empty_tracked_files(self):
        import subprocess
        import acceptance_workflow as wf
        import build_upgrade
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';fixture=root/'fixture';out=root/'out';source.mkdir();fixture.mkdir();out.mkdir()
            for name in set(build_upgrade.ROOT_FILES.values())|{'ops/runner/upgrade.py'}:
                target=source/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((ROOT/name).read_bytes())
            (source/'empty-package-marker').touch()
            (fixture/'README.md').write_text('Harmless offline fixture\n')
            path=fixture/wf.PATH;path.parent.mkdir(parents=True);path.write_text(wf.content(wf.MANAGED))
            for repo in (source,fixture):
                subprocess.run(['git','-C',str(repo),'init','-q'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(repo),'add','.'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(repo),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','offline'],check=True,capture_output=True)
            previous=root/'release.json';previous.write_text(json.dumps(dict(owner_head=upgrade.OLD_HEAD)))
            result=build_upgrade.build(source,out,fixture,previous)
            package=Path(result['package']);self.assertEqual((package/'payload/owner/empty-package-marker').read_bytes(),b'')
            import shlex,control
            commands=(package/'ACCEPTANCE.md').read_text().split('```sh\n',1)[1].split('\n```',1)[0].splitlines()
            request_ids=[shlex.split(line)[-1] for line in commands]
            self.assertEqual(len(set(request_ids)),2)
            for request in request_ids:
                self.assertEqual(len(request),32)
                self.assertEqual(control.enqueue(dict(action='queue',kind='software_acceptance_v1',title='',priority=50,repeat_seconds=0,request_id=request),lambda *a,**k:7),7)
            checks=json.loads((package/'SHA256SUMS.json').read_text())
            for name,sha in checks.items():self.assertEqual(upgrade.digest((package/name).read_bytes()),sha)
            process=subprocess.run(['/usr/bin/python3','-I',str(package/'transaction.py'),'--check'],capture_output=True,text=True)
            self.assertEqual(process.returncode,0,process.stderr);self.assertIn('SOURCE_CHECK_OK',process.stdout)

class ActualScratchBackup(unittest.TestCase):
    def test_user_backup_creates_verified_git_bundles_including_detached_head(self):
        import sqlite3,subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/'data';data.mkdir()
            source=data/'jobs.sqlite3'
            with closing(sqlite3.connect(source)) as c, c:c.execute('CREATE TABLE jobs(id INTEGER)');c.execute('INSERT INTO jobs VALUES(1)')
            for relative in ['JoTasks','jotasks-runner-interface-20261023/JoTasks','jotasks-install-20261023/candidate-control']:
                p=root/relative;p.mkdir(parents=True)
                subprocess.run(['git','-C',str(p),'init','-q'],check=True,capture_output=True)
                (p/'README').write_text('Harmless scratch backup fixture\n')
                subprocess.run(['git','-C',str(p),'add','.'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(p),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','initial'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(p),'checkout','--detach'],check=True,capture_output=True)
                (p/'README').write_text('Detached unpublished commit must survive\n')
                subprocess.run(['git','-C',str(p),'add','.'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(p),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','detached-only'],check=True,capture_output=True)
            with patch.multiple(upgrade,HOME=root,DATA=data):result=upgrade.user_backup(root/'backups')
            self.assertTrue(result['restore_verified']);self.assertEqual(result['sqlite']['jobs'],1)
            self.assertTrue(all(x['restore_verified'] for x in result['git'].values()))
            with closing(sqlite3.connect(source)) as c, c:self.assertEqual(c.execute('SELECT count(*) FROM jobs').fetchone()[0],1)

class AcceptanceReceipt(unittest.TestCase):
    def test_jocontrol_receipt_requires_complete_exact_ci_and_cleanup(self):
        import accept_repeatable as a
        r=dict(task_id='a'*32,outcome='delivered',cleanup_verified=True,ci_verified=True,tests=dict(answer_returns_42=True),hardware_action='NONE',commit_sha='b'*40,
            ci=dict(head='b'*40,attempt=1,steps_verified=True,run_id=41,job_id=42,runner_id=43))
        row=dict(status='done',last_outcome='delivered',result_truncated=False,result_excerpt=json.dumps(r))
        self.assertEqual(a.validate_receipt(row,'a'*32),r)
        for key,value in [('cleanup_verified',False),('ci_verified',False),('task_id','c'*32),('hardware_action','DMX')]:
            with self.subTest(key=key),self.assertRaises(ValueError):a.validate_receipt(row|dict(result_excerpt=json.dumps(r|{key:value})),'a'*32)
        self.assertLess(len(json.dumps(r)),1500)

class InterruptedUpgrade(unittest.TestCase):
    def test_fresh_process_recovery_after_forced_death_at_switch_boundaries(self):
        import signal
        boundaries=['after_stop','after_prepare','old_root_renamed','new_root_active','alias_active','config_active',
            'rehearsal_active','rehearsal_recorded','rehearsal_restored','rehearsal_complete','final_root_active','final_active']
        for boundary in boundaries:
            with self.subTest(boundary=boundary):
                f=TransactionFlow('test_real_filesystem_switch_rehearsal_new_grants_and_rollback_retain_claims_data');f.setUp()
                try:
                    claim=f.state/('a'*32+'.json');claim.write_text(json.dumps(dict(phase='CLEANED',grant_id='d'*32)));claim.chmod(0o600)
                    db=f.data/'jobs.sqlite3';db.write_bytes(b'LIVE_ADMISSIONS_MUST_SURVIVE')
                    before=claim.read_bytes()
                    pid=os.fork()
                    if pid==0:
                        def die():os.kill(os.getpid(),signal.SIGKILL)
                        def hook(method,predicate):
                            original=getattr(f.tx,method)
                            def wrapped(*args,**kw):
                                result=original(*args,**kw)
                                if predicate(*args,**kw):die()
                                return result
                            setattr(f.tx,method,wrapped)
                        if boundary=='after_stop':hook('stop',lambda *a:True)
                        elif boundary=='after_prepare':hook('prepare',lambda *a:True)
                        elif boundary in ('new_root_active','final_root_active'):hook('root_candidate',lambda cycle:cycle==(1 if boundary=='new_root_active' else 2))
                        elif boundary in ('rehearsal_active','final_active'):hook('activate',lambda cycle,approvals:cycle==(1 if boundary=='rehearsal_active' else 2))
                        elif boundary=='rehearsal_restored':hook('restore',lambda cycle:cycle==1)
                        elif boundary in ('rehearsal_recorded','rehearsal_complete'):hook('save',lambda phase,**kw:phase==('REHEARSAL_ACTIVE' if boundary=='rehearsal_recorded' else 'ROLLBACK_REHEARSED'))
                        elif boundary=='config_active':hook('user_fs',lambda operation,path,*a,**kw:operation=='atomic' and path==f.cfg/'runner-automatic.json')
                        elif boundary=='old_root_renamed':
                            original=os.rename
                            def rename(a,b,*args,**kw):
                                result=original(a,b,*args,**kw)
                                if Path(a)==f.install and Path(b).name=='retired-root-1':die()
                                return result
                            os.rename=rename
                        elif boundary=='alias_active':
                            original=os.symlink
                            def symlink(a,b,*args,**kw):
                                result=original(a,b,*args,**kw)
                                if Path(b)==f.tx.alias:die()
                                return result
                            os.symlink=symlink
                        try:f.tx.install()
                        finally:os._exit(99)
                    _,status=os.waitpid(pid,0)
                    self.assertTrue(os.WIFSIGNALED(status) and os.WTERMSIG(status)==signal.SIGKILL)
                    # Recovery is a SECOND process with a NEW transaction object;
                    # it can use only immutable package + durable filesystem state.
                    pid=os.fork()
                    if pid==0:
                        try:
                            recovered=upgrade.Transaction(f.m,f.stage)
                            recovered.idle=lambda **kw:upgrade.idle_claims(f.state,os.getuid())
                            recovered.recover()
                        except BaseException:
                            import traceback
                            (f.root/'recovery-error').write_text(traceback.format_exc());os._exit(88)
                        os._exit(0)
                    _,status=os.waitpid(pid,0)
                    error=(f.root/'recovery-error').read_text() if (f.root/'recovery-error').exists() else ''
                    self.assertTrue(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0,error)
                    self.assertEqual((f.install/'release.json').read_bytes(),b'old release.json')
                    self.assertEqual(json.loads((f.cfg/'runner-automatic.json').read_text()),f.old)
                    self.assertFalse(f.tx.alias.exists())
                    self.assertEqual(db.read_bytes(),b'LIVE_ADMISSIONS_MUST_SURVIVE');self.assertEqual(claim.read_bytes(),before)
                    self.assertFalse((f.cfg/'ci-approvals.json').exists())
                    self.assertEqual(json.loads(f.tx.record.read_text())['phase'],'ROLLED_BACK_AUDITS_RETAINED')
                finally:f.doCleanups()

class RecoveryDetails(unittest.TestCase):
    def test_blocked_cleanup_can_be_resolved_then_recovery_never_renews_grants(self):
        f=TransactionFlow('test_uncertain_cleanup_keeps_new_code_and_blocks_restoration');f.setUp()
        try:
            f.tx.install();grants=json.loads((f.cfg/'ci-approvals.json').read_text())['approvals']
            claim=f.state/('a'*32+'.json');claim.write_text(json.dumps(dict(phase='CLEANUP_INTENT',grant_id=grants[0]['grant_id'])));claim.chmod(0o600)
            f.tx.save('FAILED_CLEANUP_UNCONFIRMED_CODE_RETAINED')
            tx=upgrade.Transaction(f.m,f.stage);tx.idle=lambda **kw:upgrade.idle_claims(f.state,os.getuid())
            with self.assertRaises(ValueError):tx.recover()
            self.assertTrue(tx.alias.is_symlink());self.assertEqual(json.loads((f.cfg/'ci-approvals.json').read_text())['approvals'],grants)
            # Independent positive cleanup has subsequently completed; retry
            # recovery only, never start/activate/renew an installation grant.
            claim.write_text(json.dumps(dict(phase='CLEANED',grant_id=grants[0]['grant_id'])))
            with patch.object(upgrade.secrets,'token_hex',side_effect=AssertionError('RECOVERY_MUST_NOT_MINT')):
                tx.recover();tx.recover()
            self.assertFalse((f.cfg/'ci-approvals.json').exists())
            retired=[json.loads(p.read_text()) for p in f.cfg.glob('ci-approvals-retired-*.json')]
            self.assertIn(dict(schema='jotasks-ci-approvals-v1',approvals=grants),retired)
            self.assertEqual(json.loads(claim.read_text())['grant_id'],grants[0]['grant_id'])
        finally:f.doCleanups()
    def test_root_user_file_helper_is_self_contained_before_owner_source_exists(self):
        import subprocess
        f=TransactionFlow('test_partial_upgrade_error_restores_old_owner');f.setUp()
        try:
            self.assertFalse(f.tx.owner.exists())
            def execute(args,*,user=False,**kwargs):
                self.assertTrue(user,'user-controlled parent must never be written as root')
                result=subprocess.run(args,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stderr);return result.stdout
            with patch.object(upgrade,'command',side_effect=execute),patch.object(upgrade.os,'geteuid',return_value=0):
                f.tx.user_fs('atomic',f.cfg/'recovery-test',raw=b'UID1000_ONLY')
            self.assertEqual((f.cfg/'recovery-test').read_bytes(),b'UID1000_ONLY')
            self.assertEqual((f.cfg/'recovery-test').stat().st_uid,1000)
        finally:f.doCleanups()
