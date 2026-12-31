"""P0 managed-to-managed root installer regression in scratch only.

No root/service modification, grants, CLI model calls or network runners.
"""
import json,os,sys,time,unittest
from pathlib import Path
from unittest.mock import patch

import test_runner_upgrade
from test_runner_upgrade import upgrade

# Test data, not a policy pinned to a particular installed release.
FIRST_PREVIOUS='7de08d49125ed755c7d034f2f9df58bc2cceda77'
NEXT_PREVIOUS='f'*40


class ManagedGuardTests(unittest.TestCase):
    def test_old_and_new_approvals_are_never_rearmed(self):
        now=int(time.time())
        grant={'grant_id':'a'*32,'profile_sha256':'f'*64,'expires':now-1}
        original={'schema':'jotasks-ci-approvals-v1','approvals':[grant]}
        self.assertTrue(upgrade.validate_managed_grants(original,now))
        self.assertEqual(original['approvals'],[grant])
        for wrong in (
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant|{'expires':now+1}]},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant,grant]},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant|{'grant_id':'x'}]},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant|{'extra':'untrusted'}]},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant|{'expires':True}]},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant|{'profile_sha256':'z'}]},
            {'schema':'jotasks-ci-approvals-v1','approvals':{}},
            {'schema':'jotasks-ci-approvals-v1','approvals':[grant],'new_grants':True}
        ):
            with self.subTest(wrong=wrong),self.assertRaises(ValueError):
                upgrade.validate_managed_grants(wrong,now)

    def test_managed_predecessors_are_sealed_in_manifest_not_source_code(self):
        for predecessor in (FIRST_PREVIOUS,NEXT_PREVIOUS):
            manifest={'schema':'jotasks-managed-upgrade-v1','upgrade_from_managed':True,
                      'previous_owner_head':predecessor,'target_pr_number':48,
                      'target_pr_base_sha':upgrade.PR48_BASE,'head':'a'*40,
                      'previous_release_sha256':'b'*64}
            self.assertEqual(upgrade.managed_predecessor(manifest),predecessor)
            self.assertEqual(upgrade.managed_target(manifest),(48,upgrade.PR48_BASE))
            for changes in ({'previous_owner_head':upgrade.OLD_HEAD},
                            {'previous_owner_head':'not-a-sha'},
                            {'previous_owner_head':'a'*40},
                            {'upgrade_from_managed':False},{'schema':'other'},
                            {'head':predecessor}):
                with self.subTest(changes=changes),self.assertRaises(ValueError):
                    upgrade.managed_predecessor(manifest|changes)
            for changes in ({'target_pr_number':0},
                            {'target_pr_number':False},
                            {'target_pr_number':'48'},
                            {'target_pr_base_sha':'not-a-sha'},
                            {'target_pr_base_sha':'f'*40}):
                with self.subTest(changes=changes),self.assertRaises(ValueError):
                    upgrade.managed_target(manifest|changes)



class ProtectedServiceStatusTests(unittest.TestCase):
    """Real guard logic: no service start/stop or root operations."""
    GOOD = 'ActiveState=active\nMainPID=1200\nExecMainStartTimestampMonotonic=999\n'
    ABSENT = 'LoadState=not-found\nActiveState=inactive\nMainPID=0\nExecMainStartTimestampMonotonic=0\n'
    def probe(self, optional, permanent=None):
        def show(action, unit, *fields):
            self.assertEqual(action,'show')
            if unit in upgrade.PROTECTED_USER:
                return permanent if unit==upgrade.PROTECTED_USER[0] and permanent is not None else self.GOOD
            self.assertEqual(unit,upgrade.PROTECTED_OPTIONAL_USER[0])
            return optional
        with patch.object(upgrade,'userctl',side_effect=show):
            return upgrade.protected_services()

    def test_missing_historical_service_is_allowed_without_mutation(self):
        before=self.probe(self.ABSENT)
        self.assertEqual(before,self.probe(self.ABSENT))
        self.assertEqual(set(before),set(upgrade.PROTECTED_USER))

    def test_missing_permanent_service_or_broken_pid_blocks(self):
        for bad in ('ActiveState=inactive\nMainPID=0\nExecMainStartTimestampMonotonic=0\n',
                    'ActiveState=active\nMainPID=0\nExecMainStartTimestampMonotonic=999\n',
                    'ActiveState=active\nMainPID=4\nExecMainStartTimestampMonotonic=0\n'):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'PROTECTED_SERVICE_NOT_ACTIVE'):
                self.probe(self.ABSENT,bad)

    def test_existing_historical_service_is_still_protected(self):
        present='LoadState=loaded\n'+self.GOOD
        self.assertIn(upgrade.PROTECTED_OPTIONAL_USER[0],self.probe(present))
        with self.assertRaisesRegex(ValueError,'PROTECTED_SERVICE_NOT_ACTIVE'):
            self.probe('LoadState=loaded\nActiveState=inactive\nMainPID=0\nExecMainStartTimestampMonotonic=0\n')

    def test_uncertain_absence_does_not_bypass_safety(self):
        for bad in (
            'LoadState=not-found\nActiveState=active\nMainPID=1200\nExecMainStartTimestampMonotonic=999\n',
            'LoadState=not-found\nActiveState=inactive\nMainPID=0\nExecMainStartTimestampMonotonic=999\n',
            'LoadState=error\nActiveState=inactive\nMainPID=0\nExecMainStartTimestampMonotonic=0\n',
            ''):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.probe(bad)


class ManagedFlowTests(unittest.TestCase):
    def setUp(self):
        f=test_runner_upgrade.TransactionFlow('test_real_filesystem_switch_rehearsal_new_grants_and_rollback_retain_claims_data')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f=f
        f.opt.mkdir(mode=0o700)
        (f.opt/'releases').mkdir(mode=0o700)
        self.oldowner=f.opt/'releases'/FIRST_PREVIOUS
        self.oldowner.mkdir(mode=0o700)
        for n in ('jotasks.py','control.py'):(self.oldowner/n).write_text('ORIGINAL_CODE_MUST_SURVIVE')
        (f.opt/'owner').symlink_to(self.oldowner)
        f.old={'schema':'jotasks-runner-automatic-v2','approved':True}
        (f.cfg/'runner-automatic.json').write_text(json.dumps(f.old))
        self.grants={'schema':'jotasks-ci-approvals-v1','approvals':[
            {'grant_id':'a'*32,'profile_sha256':'f'*64,'expires':1},
            {'grant_id':'b'*32,'profile_sha256':'f'*64,'expires':1}]}
        (f.cfg/'ci-approvals.json').write_text(json.dumps(self.grants))
        (f.cfg/'ci-approvals.json').chmod(0o600)
        (f.install/'profiles.json').write_bytes(b'payload')
        f.m=dict(f.m,upgrade_from_managed=True,
                 previous_owner_head=FIRST_PREVIOUS,
                 target_pr_number=48,target_pr_base_sha=upgrade.PR48_BASE,
                 schema='jotasks-managed-upgrade-v1')
        f.m['files']['root/profiles.json']=f.m['files']['root/daemon.py']
        for unit,script in zip(upgrade.USER_UNITS,('jotasks.py','control.py')):
            drop=f.home/'.config/systemd/user'/(unit+'.d')/upgrade.DROP
            drop.write_text('[Service]\nWorkingDirectory='+str(f.opt/'owner')+
                '\nExecStart=\nExecStart=/usr/bin/python3 -u '+str(f.opt/'owner'/script)+
                (' serve --bind 127.0.0.1' if script=='jotasks.py' else '')+'\n')
            drop.chmod(0o600)
        self.old_root=(f.install/'release.json').read_bytes()
        self.original_grants=(f.cfg/'ci-approvals.json').read_bytes()
        self.tx=upgrade.ManagedTransaction(f.m,f.stage)
        self.tx.idle=lambda **kw:upgrade.idle_claims(f.state,os.getuid())
        self.seen=[]
        def health(path,*,development=False):
            self.seen.append((str(path),development))
            f.health(path)
        self.host_guard=patch.object(upgrade,'verify_managed_previous',side_effect=lambda m:self.oldowner)
        self.host_guard.start();self.addCleanup(self.host_guard.stop)
        # Synthetic root observation only. The real generator is covered by
        # separate tests; this flow has no host-root execution.
        self.attestation=b'fixture-root-attestation'
        proof=patch.object(upgrade,'root_curl_attestation',return_value=self.attestation)
        proof.start();self.addCleanup(proof.stop)
        self.health_guard=patch.object(upgrade,'health_managed',side_effect=health)
        self.health_guard.start();self.addCleanup(self.health_guard.stop)

    def test_next_managed_release_reuses_same_rehearsal_and_rollback(self):
        # A genuinely different previous release needs no code change:
        # the manifest-selected alias is used for both cutover and rollback.
        new_old=self.f.opt/'releases'/NEXT_PREVIOUS
        self.oldowner.rename(new_old)
        self.f.opt.joinpath('owner').unlink()
        self.f.opt.joinpath('owner').symlink_to(new_old)
        self.oldowner=new_old
        self.f.m['previous_owner_head']=NEXT_PREVIOUS
        self.f.m['target_pr_number']=52
        self.f.m['target_pr_base_sha']='c'*40
        self.tx=upgrade.ManagedTransaction(self.f.m,self.f.stage)
        self.tx.idle=lambda **kw:upgrade.idle_claims(self.f.state,os.getuid())
        self.tx.install()
        self.assertEqual(self.tx.alias.readlink(),self.tx.owner)
        self.assertEqual(self.original_grants,
                         (self.f.cfg/'ci-approvals.json').read_bytes())
        self.tx.restore_managed('operator')
        self.assertEqual(self.tx.alias.readlink(),new_old)
        self.assertEqual((self.f.install/'release.json').read_bytes(),self.old_root)
        self.assertEqual(self.original_grants,
                         (self.f.cfg/'ci-approvals.json').read_bytes())

    def test_rehearsal_rollback_and_final_switch_never_create_grants(self):
        f=self.f
        self.tx.install()
        self.assertEqual(json.loads(self.tx.record.read_text())['phase'],'INSTALLED_NO_NEW_APPROVALS')
        self.assertEqual(self.tx.alias.readlink(),self.tx.owner)
        self.assertEqual(self.original_grants,(f.cfg/'ci-approvals.json').read_bytes())
        self.assertEqual([x[1] for x in self.seen],[False,True,False,True])
        self.assertEqual((f.install/'curl-transport.json').read_bytes(),self.attestation)
        root_manifest=json.loads((f.install/'release.json').read_bytes())
        self.assertEqual(root_manifest['files']['curl-transport.json']['sha256'],
                         upgrade.digest(self.attestation))
        claim=f.state/('a'*32+'.json')
        claim.write_text(json.dumps({'phase':'CLEANED','grant_id':'a'*32}))
        claim.chmod(0o600)
        db=f.data/'jobs.sqlite3';db.write_bytes(b'EXISTING_ADMISSIONS_MUST_SURVIVE')
        before=claim.read_bytes()
        self.tx.restore_managed('operator')
        self.assertEqual(self.tx.alias.readlink(),self.oldowner)
        self.assertEqual((f.install/'release.json').read_bytes(),self.old_root)
        self.assertEqual((f.cfg/'ci-approvals.json').read_bytes(),self.original_grants)
        self.assertEqual(claim.read_bytes(),before)
        self.assertEqual(db.read_bytes(),b'EXISTING_ADMISSIONS_MUST_SURVIVE')
        self.assertTrue(self.tx.owner.exists()) # retain source for audit
        with self.assertRaises(ValueError):self.tx.install()

    def test_caller_cannot_supply_root_transport_attestation(self):
        self.f.m['files']['root/curl-transport.json']=self.f.m['files']['root/daemon.py']
        with self.assertRaisesRegex(ValueError,'CURL_ATTESTATION_RESERVED'):
            self.tx.install()
        self.assertEqual(self.f.events,[])

    def test_drifting_transport_attestation_aborts_and_restores(self):
        with patch.object(upgrade,'root_curl_attestation',
                          side_effect=[b'initial',b'changed']):
            with self.assertRaisesRegex(ValueError,'CURL_ATTESTATION_DRIFT'):
                self.tx.install()
        self.assertEqual(self.tx.alias.readlink(),self.oldowner)
        self.assertEqual((self.f.install/'release.json').read_bytes(),self.old_root)
        self.assertEqual((self.f.cfg/'ci-approvals.json').read_bytes(),self.original_grants)

    def test_corrupted_payload_old_alias_or_root_profile_blocks_before_stop(self):
        f=self.f
        f.install.joinpath('profiles.json').write_bytes(b'DRIFT')
        with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(f.events,[])
        f.install.joinpath('profiles.json').write_bytes(b'payload')
        self.tx.alias.unlink()
        self.tx.alias.symlink_to(f.root/'outside')
        with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(f.events,[])
        self.assertFalse(self.tx.record.exists())

    def test_unknown_retained_directory_blocks_before_service_stop(self):
        unknown=self.f.opt/'unexpected'
        unknown.write_bytes(b'UNTRUSTED')
        with self.assertRaises(ValueError):self.tx.install()
        self.assertEqual(self.f.events,[])

    def test_uncertain_root_claim_blocks_rollback_and_preserves_code(self):
        self.tx.install()
        claim=self.f.state/('a'*32+'.json')
        claim.write_text(json.dumps({'phase':'REGISTERED'}));claim.chmod(0o600)
        with self.assertRaises(ValueError):self.tx.restore_managed('blocked')
        self.assertEqual(self.tx.alias.readlink(),self.tx.owner)
        self.assertEqual((self.f.install/'daemon.py').read_bytes(),b'payload')

    def test_corrupted_backup_blocks_rollback_without_rewriting_grants(self):
        self.tx.install()
        before=(self.f.cfg/'ci-approvals.json').read_bytes()
        (self.tx.previous/'daemon.py').write_bytes(b'CORRUPT_BACKUP')
        with self.assertRaises(ValueError):self.tx.restore_managed('blocked')
        self.assertEqual(before,(self.f.cfg/'ci-approvals.json').read_bytes())
        self.assertEqual(self.tx.alias.readlink(),self.tx.owner)

class ManagedCrashSafety(unittest.TestCase):
    def test_recovery_after_multiple_forced_process_deaths(self):
        import signal
        for boundary in ('after_stop','after_prepare','after_root_switch',
                         'after_alias_swap','rehearsal_active','rehearsal_restored',
                         'final_active'):
            with self.subTest(boundary=boundary):
                # New isolated scratch fixture each time, using this same setup
                # would mutate shared test state, so run in a dedicated fixture.
                f=ManagedFlowTests('test_rehearsal_rollback_and_final_switch_never_create_grants')
                f.setUp()
                try:
                    claim=f.f.state/('a'*32+'.json')
                    claim.write_text(json.dumps({'phase':'CLEANED'}));claim.chmod(0o600)
                    db=f.f.data/'jobs.sqlite3';db.write_bytes(b'KEEP')
                    pid=os.fork()
                    if pid==0:
                        tx=f.tx
                        def die():os.kill(os.getpid(),signal.SIGKILL)
                        def hook(name,predicate):
                            original=getattr(tx,name)
                            def wrapped(*a,**kw):
                                result=original(*a,**kw)
                                if predicate(*a,**kw):die()
                                return result
                            setattr(tx,name,wrapped)
                        if boundary=='after_stop':hook('stop',lambda *a,**kw:True)
                        if boundary=='after_prepare':hook('prepare_owner',lambda *a,**kw:True)
                        if boundary=='after_root_switch':hook('root_candidate',lambda cycle:cycle==1)
                        if boundary=='after_alias_swap':hook('swap_alias',lambda old,new:new==tx.owner)
                        if boundary=='rehearsal_active':hook('activate_managed',lambda cycle:cycle==1)
                        if boundary=='rehearsal_restored':hook('restore_managed',lambda cycle,**kw:cycle==1)
                        if boundary=='final_active':hook('activate_managed',lambda cycle:cycle==2)
                        try:tx.install()
                        except BaseException:
                            import traceback
                            (f.f.root/'install-error').write_text(traceback.format_exc())
                        os._exit(77)
                    _,status=os.waitpid(pid,0)
                    self.assertTrue(os.WIFSIGNALED(status) and os.WTERMSIG(status)==signal.SIGKILL, (boundary,status,(f.f.root/'install-error').read_text() if (f.f.root/'install-error').exists() else ''))
                    pid=os.fork()
                    if pid==0:
                        try:
                            tx=upgrade.ManagedTransaction(f.f.m,f.f.stage)
                            tx.idle=lambda **kw:upgrade.idle_claims(f.f.state,os.getuid())
                            tx.recover()
                        except BaseException:
                            import traceback
                            (f.f.root/'recovery-error').write_text(traceback.format_exc())
                            os._exit(90)
                        os._exit(0)
                    _,status=os.waitpid(pid,0)
                    error=(f.f.root/'recovery-error').read_text() if (f.f.root/'recovery-error').exists() else ''
                    self.assertTrue(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0, boundary+' '+error)
                    self.assertEqual(f.tx.alias.readlink(),f.oldowner)
                    self.assertEqual((f.f.install/'release.json').read_bytes(),f.old_root)
                    self.assertEqual((f.f.cfg/'ci-approvals.json').read_bytes(),f.original_grants)
                    self.assertEqual(db.read_bytes(),b'KEEP')
                    self.assertEqual(claim.read_bytes(),json.dumps({'phase':'CLEANED'}).encode())
                    self.assertEqual(json.loads(f.tx.record.read_text())['phase'],'ROLLED_BACK_AUDITS_RETAINED')
                finally:f.doCleanups()


class ManagedBuilderTests(unittest.TestCase):
    def test_target_pr_metadata_is_read_only_pinned_and_fail_closed(self):
        import build_upgrade
        from types import SimpleNamespace
        import json
        sha='a'*40
        base='b'*40
        candidate={'number':52,'state':'open','draft':True,
                   'head':{'sha':sha,'repo':{'full_name':'jo-reference-owner/JoTasks'}},
                   'base':{'sha':base,'repo':{'full_name':'jo-reference-owner/JoTasks'}}}
        def response(data,code=0):
            return SimpleNamespace(returncode=code,stdout=json.dumps(data),stderr='')
        with patch.object(build_upgrade.subprocess,'run',return_value=response(candidate)) as run:
            self.assertEqual(build_upgrade.current_pr_base(sha,52),base)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0],
                ['/usr/bin/gh','api','--hostname','github.com',
                 'repos/jo-reference-owner/JoTasks/pulls/52'])
        for altered in (candidate|{'draft':False},
                        candidate|{'state':'closed'},
                        candidate|{'number':53},
                        candidate|{'base':{'sha':base,'repo':{'full_name':'other/repo'}}},
                        candidate|{'head':{'sha':sha,'repo':{'full_name':'other/repo'}}},
                        candidate|{'head':{'sha':'c'*40,
                                           'repo':{'full_name':'jo-reference-owner/JoTasks'}}}):
            with self.subTest(altered=altered),patch.object(
                build_upgrade.subprocess,'run',return_value=response(altered)):
                with self.assertRaises(ValueError):
                    build_upgrade.current_pr_base(sha,52)
        with patch.object(build_upgrade.subprocess,'run',return_value=response(candidate,1)):
            with self.assertRaises(ValueError):
                build_upgrade.current_pr_base(sha,52)
        with patch.object(build_upgrade.subprocess,'run',return_value=response(candidate)):
            with self.assertRaises(ValueError):
                build_upgrade.current_pr_base(sha,52,expected_base='d'*40)
        with self.assertRaises(ValueError):build_upgrade.current_pr_base(sha,True)

    def test_exact_managed_fixture_build_is_pinned_and_issues_no_grants(self):
        import hashlib,subprocess,tempfile,build_upgrade,ci_profiles,acceptance_workflow as wf
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';fixture=root/'fixture';out=root/'out'
            for x in (source,fixture,out):x.mkdir()
            original=Path(__file__).resolve().parents[1]
            for name in set(build_upgrade.ROOT_FILES.values())|{'ops/runner/upgrade.py'}:
                target=source/name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes((original/name).read_bytes())
            (fixture/'README.md').write_text('Harmless scratch fixture\n')
            workflow=fixture/wf.PATH;workflow.parent.mkdir(parents=True,exist_ok=True)
            workflow.write_text(wf.content(wf.MANAGED))
            for repo in (source,fixture):
                subprocess.run(['git','-C',str(repo),'init','-q'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(repo),'add','.'],check=True,capture_output=True)
                subprocess.run(['git','-C',str(repo),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','safe fixture'],check=True,capture_output=True)
            parent=subprocess.check_output(['git','-C',str(fixture),'rev-parse','HEAD'],text=True).strip()
            profile=ci_profiles.Profile('repeatable-smoke-v1',wf.REPOSITORY,wf.REPOSITORY_ID,'ci-repeatable-v1',parent,
                hashlib.sha256(wf.content(wf.MANAGED).encode()).hexdigest(),wf.MANAGED_LABEL,'smoke-answer42-v1').validate()
            current=root/'current';current.mkdir()
            release=current/'release.json'
            release.write_text(json.dumps({'owner_head':FIRST_PREVIOUS,
                                          'files':{},'hardware_action':'NONE'}))
            (current/'profiles.json').write_text(json.dumps({'schema':ci_profiles.SCHEMA,'profiles':[profile.value()]}))
            prior_root=current/'old-root';prior_root.mkdir(mode=0o755)
            prior_root.chmod(0o755)
            (prior_root/'jotasks.py').write_text('root-owned source simulated in scratch')
            (prior_root/'jotasks.py').chmod(0o644)
            with patch.object(upgrade,'protected',return_value=None):
                result=build_upgrade.build(source,out,fixture,release,prior_root,
                                     target_pr_number=48,target_pr_base_sha=upgrade.PR48_BASE)
            package=Path(result['package'])
            m=json.loads((package/'manifest.json').read_text())
            self.assertTrue(m['upgrade_from_managed'])
            self.assertEqual(m['previous_owner_head'],FIRST_PREVIOUS)
            self.assertEqual(m['target_pr_number'],48)
            self.assertEqual(m['previous_release_sha256'],hashlib.sha256(release.read_bytes()).hexdigest())
            with patch.object(upgrade,'protected',return_value=None):
                self.assertEqual(m['previous_owner_tree_sha256'],upgrade.managed_release_digest(prior_root,uid=os.geteuid()))
            self.assertNotIn('--request-id',(package/'ACCEPTANCE.md').read_text())
            self.assertIn('ZERO new grants',(package/'ADMIN_INSTALL.md').read_text())
            # A second ordinary managed release is accepted by the same
            # builder, with a new, independently sealed predecessor identity.
            prior=json.loads(release.read_text())
            release.write_text(json.dumps(prior | {'owner_head':NEXT_PREVIOUS}))
            (root/'following').mkdir()
            with patch.object(upgrade,'protected',return_value=None):
                following=build_upgrade.build(source,root/'following',fixture,
                    release,prior_root,target_pr_number=52,
                    target_pr_base_sha='b'*40)
            next_package=Path(following['package'])
            next_manifest=json.loads((next_package/'manifest.json').read_text())
            self.assertEqual(next_manifest['previous_owner_head'],NEXT_PREVIOUS)
            self.assertEqual(next_manifest['target_pr_number'],52)
            self.assertEqual(next_manifest['target_pr_base_sha'],'b'*40)
            self.assertNotIn('--request-id',(next_package/'ACCEPTANCE.md').read_text())
            self.assertEqual(subprocess.run(
                ['/usr/bin/python3','-I',str(next_package/'transaction.py'),'--check'],
                capture_output=True,text=True).returncode,0)
            release.write_text(json.dumps(prior))
            completed=subprocess.run(['/usr/bin/python3','-I',str(package/'transaction.py'),'--check'],
                                       capture_output=True,text=True)
            self.assertEqual(completed.returncode,0,completed.stderr)
            self.assertIn('SOURCE_CHECK_OK',completed.stdout)
            # A mutated policy or profile must not yield any install package.
            (current/'profiles.json').write_text('{}')
            with self.assertRaises(ValueError):
                build_upgrade.build(source,out,fixture,release,prior_root,
                                     target_pr_number=48,target_pr_base_sha=upgrade.PR48_BASE)

    def test_remote_pr48_chain_and_future_number_are_head_and_base_pinned(self):
        from unittest.mock import patch
        import acceptance_workflow as wf,ci_profiles,hashlib,base64
        parent='f'*40
        profile=ci_profiles.Profile('repeatable-smoke-v1',wf.REPOSITORY,wf.REPOSITORY_ID,
            'ci-repeatable-v1',parent,hashlib.sha256(wf.content(wf.MANAGED).encode()).hexdigest(),
            wf.MANAGED_LABEL,'smoke-answer42-v1').validate()
        head='e'*40
        m={'head':head,'profile':profile.value(),'upgrade_from_managed':True,
           'target_pr_number':48,'target_pr_base_sha':upgrade.PR48_BASE,
           'previous_owner_head':FIRST_PREVIOUS,'schema':'jotasks-managed-upgrade-v1'}
        def github(url,*,wrong_head=False,wrong_base=False,
                   wrong_parent_head=False,wrong_parent_base=False):
            if url.endswith('/pulls/48'):
                return {'number':48,'state':'open','draft':True,
                        'head':{'sha':'a'*40 if wrong_head else head,
                                'repo':{'full_name':'jo-reference-owner/JoTasks'}},
                        'base':{'sha':'b'*40 if wrong_base else upgrade.PR48_BASE,
                                'repo':{'full_name':'jo-reference-owner/JoTasks'}}}
            if url.endswith('/pulls/52') or url.endswith('/pulls/53'):
                return {'number':52,'state':'open','draft':True,
                        'head':{'sha':'a'*40 if wrong_head else head,
                                'repo':{'full_name':'jo-reference-owner/JoTasks'}},
                        'base':{'sha':'b'*40 if wrong_base else 'c'*40,
                                'repo':{'full_name':'jo-reference-owner/JoTasks'}}}
            if url.endswith('/pulls/46'):
                return {'head':{'sha':'c'*40 if wrong_parent_head else upgrade.PR48_BASE},
                        'base':{'sha':'d'*40 if wrong_parent_base else upgrade.PR46_PARENT}}
            if url=='repos/'+wf.REPOSITORY:
                return {'id':wf.REPOSITORY_ID,'private':True,'archived':False}
            if '/git/ref/heads/' in url:return {'object':{'sha':parent}}
            if '/contents/' in url:return {'content':base64.b64encode(wf.content(wf.MANAGED).encode()).decode()}
            if '/actions/runners?' in url:return {'total_count':0,'runners':[]}
            raise AssertionError('Unexpected remote '+url)
        with patch.object(upgrade,'github',side_effect=github):
            upgrade.fresh_remote(m)
        for kw in ({'wrong_head':True},{'wrong_base':True},
                   {'wrong_parent_head':True},{'wrong_parent_base':True}):
            with self.subTest(kw=kw):
                with patch.object(upgrade,'github',side_effect=lambda url:github(url,**kw)):
                    with self.assertRaises(ValueError):upgrade.fresh_remote(m)
        with patch.object(upgrade,'github',side_effect=lambda url:github(url)):
            with self.assertRaises(ValueError):
                upgrade.fresh_remote(m|{'target_pr_number':52})
        # No new hardcoded pull-request number or historical parent chain
        # is needed for the second reviewed delivery.
        second=m|{'target_pr_number':52,'target_pr_base_sha':'c'*40,
                   'previous_owner_head':NEXT_PREVIOUS}
        with patch.object(upgrade,'github',side_effect=lambda url:github(url)):
            upgrade.fresh_remote(second)
        for changes in ({'target_pr_base_sha':'d'*40},
                        {'target_pr_number':53},
                        {'previous_owner_head':'garbage'}):
            with self.subTest(changes=changes):
                with patch.object(upgrade,'github',side_effect=lambda url:github(url)):
                    with self.assertRaises(ValueError):upgrade.fresh_remote(second|changes)


if __name__=='__main__':
    unittest.main()
