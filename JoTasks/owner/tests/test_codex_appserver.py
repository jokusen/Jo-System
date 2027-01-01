"""Real offline JSONL peer; never calls a provider or touches productive state."""
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import ai_software

SOURCE = '''def merge_intervals(intervals):
    if type(intervals) is not list or len(intervals) > 128:
        raise ValueError()
    for pair in intervals:
        if type(pair) is not list or len(pair) != 2:
            raise ValueError()
        if any(type(n) is not int for n in pair) or not -1000000 <= pair[0] <= pair[1] <= 1000000:
            raise ValueError()
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out
'''

class AppServerTests(unittest.TestCase):
    def setUp(self):
        self.api=importlib.import_module('codex_appserver')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.bound=ai_software.request('a'*32,'b'*40)

    def peer(self,mode='ok',server_version='0.160.1',client_version='0.160.1'):
        answer=json.dumps(dict(task_id=self.bound['task_id'],parent_sha=self.bound['parent_sha'],
            spec_sha256=self.bound['spec_sha256'],path='intervals.py',content=SOURCE))
        script=self.root/'peer.py'
        script.write_text('''import json,sys,time
MODE=MODE_VALUE
ANSWER=ANSWER_VALUE
def emit(v):print(json.dumps(v),flush=True)
for raw in sys.stdin:
 q=json.loads(raw);m=q['method'];i=q.get('id')
 if m=='initialize':emit({'id':i,'result':{'userAgent':'codex-cli/'+SERVER_VERSION_VALUE}})
 elif m=='initialized':continue
 elif m=='account/read':emit({'id':i,'result':{'account':{'type':'chatgpt','email':'not-retained','planType':'pro'},'requiresOpenaiAuth':True}})
 elif m=='thread/start':
  assert q['params']['approvalPolicy']=='never' and q['params']['sandbox']=='read-only'
  sandbox={'type':'readOnly','networkAccess':False}
  if MODE=='unsafe_effective_external':sandbox={'type':'externalSandbox','networkAccess':'restricted'}
  if MODE=='unsafe_effective_full':sandbox={'type':'dangerFullAccess'}
  if MODE=='unsafe_effective_network':sandbox={'type':'readOnly','networkAccess':True}
  if MODE=='unsafe_effective_write':sandbox={'type':'workspaceWrite','writableRoots':[],'networkAccess':False}
  emit({'id':i,'result':{'thread':{'id':'t1'},'model':'test-model','modelProvider':'openai','approvalPolicy':'never','sandbox':sandbox}})
 elif m=='turn/start':
  assert q['params']['threadId']=='t1' and len(q['params']['input'])==1
  assert q['params']['approvalPolicy']=='never'
  assert q['params']['sandboxPolicy']=={'type':'readOnly','networkAccess':False}
  schema=q['params']['outputSchema']
  expected=json.loads(ANSWER)
  assert schema['type']=='object' and schema['additionalProperties'] is False
  assert set(schema['required'])==set(expected)
  assert set(schema['properties'])==set(expected)
  assert schema['properties']['content']=={'type':'string'}
  for key in ('task_id','parent_sha','spec_sha256','path'):
   assert schema['properties'][key]=={'type':'string','enum':[expected[key]]}
  if MODE=='reply_first':emit({'id':i,'result':{'turn':{'id':'u1','status':'inProgress','items':[]}}})
  emit({'method':'turn/started','params':{'threadId':'t1','turn':{'id':'u1','status':'inProgress','items':[]}}})
  if MODE!='reply_first':emit({'id':i if MODE!='wrong_id' else i+99,'result':{'turn':{'id':'u1','status':'inProgress','items':[]}}})
  if MODE in ('hang','cancel'):continue
  if MODE=='tool_request':emit({'id':999,'method':'item/commandExecution/requestApproval','params':{'secret':'MUST_NOT_ESCAPE'}});continue
  if MODE=='oversize':print('x'*40000,flush=True);continue
  if MODE=='bad_json':print('{broken',flush=True);continue
  if MODE=='tool_item':emit({'method':'item/started','params':{'threadId':'t1','turnId':'u1','item':{'type':'commandExecution','id':'c1'}}});continue
  item={'type':'agentMessage','id':'m1','text':ANSWER if MODE!='bad_answer' else '{}'}
  emit({'method':'item/completed','params':{'threadId':'wrong' if MODE=='wrong_thread' else 't1','turnId':'u1','item':item}})
  if MODE=='duplicate':emit({'method':'item/completed','params':{'threadId':'t1','turnId':'u1','item':item}})
  usage={'inputTokens':10,'cachedInputTokens':0,'outputTokens':100,'reasoningOutputTokens':0,'totalTokens':110}
  if MODE!='no_usage':emit({'method':'thread/tokenUsage/updated','params':{'threadId':'t1','turnId':'u1','tokenUsage':{'last':usage,'total':usage,'modelContextWindow':10000}}})
  emit({'method':'turn/completed','params':{'threadId':'t1','turn':{'id':'u1','status':'failed' if MODE=='failed' else 'completed','items':[],'error':{'message':'PRIVATE_ERROR'} if MODE=='failed' else None}}})
 elif m=='turn/interrupt':
  assert q['params']=={'threadId':'t1','turnId':'u1'}
  emit({'id':i,'result':{}})
  emit({'method':'turn/completed','params':{'threadId':'t1','turn':{'id':'u1','status':'interrupted','items':[],'error':None}}})
'''.replace('MODE_VALUE',repr(mode)).replace('ANSWER_VALUE',repr(answer))
           .replace('SERVER_VERSION_VALUE',repr(server_version)))
        proc=subprocess.Popen([sys.executable,'-I',str(script)],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        self.addCleanup(lambda:self.api.stop(proc))
        return self.api.Client(proc,timeout_seconds=.5,cli_version=client_version)

    def project_peer(self,mode="ok",index=1):
        answer=({"status":"ready","tasks":[{"function":"layout","test_file":"tests/test_new.py","objective":"Prüfe Achsen"}],"reason":""}
                if index==2 else {"status":"ready","tasks":[
                    {"paths":["jodata/a.py","tests/test_a.py"],"objective":"First synthetic part"},
                    {"paths":["jodata/b.py","tests/test_b.py"],"objective":"Second synthetic part"}],"reason":""}
                if index==3 else {"status":"ready","edits":[{"path":"tests/test_example.py","old":"old","new":"x"*10000}],"reason":""})
        script=self.root/'project_peer.py'
        script.write_text("""
import sys,json
mode=MODE
answer=ANSWER
def emit(value):print(json.dumps(value),flush=True)
for line in sys.stdin:
 q=json.loads(line);method=q["method"];i=q.get("id")
 if method=="initialize":emit({"id":i,"result":{"userAgent":"codex-cli/0.177.3"}})
 elif method=="initialized":continue
 elif method=="account/read":
  assert q["params"]["refreshToken"] is False
  emit({"id":i,"result":{"account":{"type":"apiKey" if mode=="api" else "chatgpt"}}})
 elif method=="thread/start":
  assert mode!="api"
  assert "model" not in q["params"]
  assert q["params"]["approvalPolicy"]=="never" and q["params"]["sandbox"]=="read-only" and q["params"]["ephemeral"]
  emit({"id":i,"result":{"thread":{"id":"t"},"model":"subscription-default","modelProvider":"openai","approvalPolicy":"never","sandbox":{"type":"readOnly","networkAccess":mode=="unsafe"}}})
 elif method=="turn/start":
  assert mode not in ("api","unsafe")
  assert q["params"]["sandboxPolicy"]=={"type":"readOnly","networkAccess":False}
  schema=q["params"]["outputSchema"]
  field="tasks" if "tasks" in answer else "edits"
  assert set(schema["required"])=={"status",field,"reason"} and schema["additionalProperties"] is False
  item=schema["properties"][field]["items"]
  assert item["additionalProperties"] is False
  assert set(item["required"])==set(answer[field][0])
  assert set(item["properties"])==set(answer[field][0])
  if "paths" in item["properties"]:
   assert item["properties"]["paths"]=={"type":"array","items":{"type":"string"}}
   assert item["properties"]["objective"]=={"type":"string"}
  emit({"method":"turn/started","params":{"threadId":"t","turn":{"id":"u"}}})
  emit({"id":i,"result":{"turn":{"id":"u"}}})
  if mode=="tool":emit({"method":"item/started","params":{"threadId":"t","turnId":"u","item":{"type":"commandExecution"}}});continue
  emit({"method":"item/completed","params":{"threadId":"t","turnId":"u","item":{"type":"agentMessage","text":json.dumps(answer)}}})
  usage={"inputTokens":1000,"cachedInputTokens":0,"outputTokens":2000,"reasoningOutputTokens":100,"totalTokens":3000}
  emit({"method":"thread/tokenUsage/updated","params":{"threadId":"t","turnId":"u","tokenUsage":{"total":usage}}})
  emit({"method":"turn/completed","params":{"threadId":"t","turn":{"id":"u","status":"completed","items":[]}}})
""".replace("MODE",repr(mode)).replace("ANSWER",repr(answer)))
        proc=subprocess.Popen([sys.executable,'-I',str(script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        self.addCleanup(lambda:self.api.stop(proc))
        return self.api.Client(proc,2,cli_version="0.177.3",project=True),answer

    def test_project_protocol_supports_large_structured_edit_and_subscription_usage(self):
        client,answer=self.project_peer()
        result=client.run_project({"provider":"codex","prompt":"synthetic public source","index":1},"/tmp")
        self.assertEqual(result["status"],"SUCCEEDED",result)
        self.assertEqual(result["candidate"],answer)
        self.assertEqual(result["usage"]["output_tokens"],2000)

    def test_project_protocol_supports_decomposition_schema(self):
        client,answer=self.project_peer(index=2)
        result=client.run_project({"provider":"codex","prompt":"synthetic public source","index":2},"/tmp")
        self.assertEqual(result["status"],"SUCCEEDED",result)
        self.assertEqual(result["candidate"],answer)

    def test_project_protocol_supports_compound_plan_and_edit_schemas(self):
        for index in (3,4):
            with self.subTest(index=index):
                client,answer=self.project_peer(index=index)
                result=client.run_project({"provider":"codex","prompt":"synthetic public source","index":index},"/tmp")
                self.assertEqual(result["status"],"SUCCEEDED",result)
                self.assertEqual(result["candidate"],answer)

    def test_project_output_schema_rejects_unknown_index_types(self):
        for index in (-1,5,True,3.0,"3",None):
            with self.subTest(index=index),self.assertRaisesRegex(ValueError,"APPSERVER_PROJECT_INDEX"):
                self.api.project_output_schema(index)

    def test_project_protocol_denies_api_auth_unsafe_policy_and_tool_events(self):
        for mode,reason in (("api","SUBSCRIPTION_AUTH_REQUIRED"),("unsafe","EFFECTIVE_POLICY_MISMATCH"),("tool","TOOL_ITEM_FORBIDDEN")):
            with self.subTest(mode=mode):
                client,_=self.project_peer(mode)
                result=client.run_project({"provider":"codex","prompt":"synthetic public source","index":1},"/tmp")
                self.assertEqual(result,{"status":"FAILED","reason":reason})

    def test_project_metadata_and_exact_user_echo(self):
        client,_=self.project_peer()
        client.thread='t';client.project_prompt='public input'
        self.assertTrue(client.text_item({'type':'userMessage','content':[{'type':'text','text':'public input','text_elements':[]}]}))
        self.assertFalse(client.text_item({'type':'userMessage','content':[{'type':'text','text':'different'}]}))
        self.assertFalse(client.text_item({'type':'commandExecution'}))
        remote={'method':'remoteControl/status/changed','params':{'environmentId':None,'installationId':None,'serverName':None,'status':'disabled'}}
        self.assertTrue(client.project_metadata(remote))
        remote['params']['status']='enabled'
        with self.assertRaises(self.api.ProtocolError):client.project_metadata(remote)
        with self.assertRaises(self.api.ProtocolError):client.project_metadata({'method':'configWarning','params':{'summary':'unknown'}},startup=True)
        with self.assertRaises(self.api.ProtocolError):client.project_metadata({'method':'warning','params':{'threadId':'t','message':'unknown'}})
        client.selector.close()

    def test_outer_sandbox_network_and_readonly_bind_contract(self):
        auth=self.root/'auth.json'
        native=self.root/'codex'
        offline=self.api._outer_sandbox_argv(native,auth,network=False,timeout_seconds=4)
        provider=self.api._outer_sandbox_argv(native,auth,network=True,timeout_seconds=4)
        self.assertEqual(offline[:-1],provider)
        self.assertEqual(offline[-1],'--unshare-net')
        self.assertNotIn('--unshare-net',provider)
        for src,dst in ((auth,auth),(native,'/codex')):
            self.assertIn(['--ro-bind',str(src),str(dst)],
                          [provider[i:i+3] for i in range(len(provider)-2)])
        self.assertNotIn('--bind',provider)
        self.assertIn('--tmpfs',provider)

    def test_nested_probe_uses_provider_network_mode(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        proc=SimpleNamespace(returncode=0,communicate=lambda timeout:(b'',b''))
        runtime=SimpleNamespace(cli_path=self.root/'codex',scratch_root=self.root,
            native_sha256='f'*64,cli_version='0.160.1')
        with patch.object(self.api,'launch',return_value=proc) as launch, patch.object(self.api,'stop'):
            self.assertTrue(self.api.sandbox_available(runtime))
        self.assertIs(launch.call_args.kwargs['network'],True)
        self.assertIs(launch.call_args.kwargs['check_sandbox'],True)

    def test_nested_probe_rejects_output_warnings_and_bad_exit(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        runtime=SimpleNamespace(cli_path=self.root/'codex',scratch_root=self.root,
            native_sha256='f'*64,cli_version='0.160.1')
        cases=(
            (0,b'',b'warning on stderr'),
            (0,b'unexpected stdout',b''),
            (0,b'unexpected stdout',b'warning on stderr'),
            (1,b'',b''),
            (-9,b'',b''),
        )
        for exit_code,stdout,stderr in cases:
            with self.subTest(exit_code=exit_code,stdout=stdout,stderr=stderr):
                proc=SimpleNamespace(returncode=exit_code,
                    communicate=lambda timeout, o=stdout, e=stderr:(o,e))
                with patch.object(self.api,'launch',return_value=proc), patch.object(self.api,'stop'):
                    self.assertFalse(self.api.sandbox_available(runtime))

    def test_output_schema_binds_exact_request_and_disallows_extra_fields(self):
        schema=self.api.bound_output_schema(self.bound)
        self.assertEqual(schema['type'],'object')
        self.assertIs(schema['additionalProperties'],False)
        self.assertEqual(set(schema['required']),
                         {'task_id','parent_sha','spec_sha256','path','content'})
        self.assertEqual(schema['properties']['task_id']['enum'],[self.bound['task_id']])
        self.assertEqual(schema['properties']['parent_sha']['enum'],[self.bound['parent_sha']])
        self.assertEqual(schema['properties']['spec_sha256']['enum'],[self.bound['spec_sha256']])
        self.assertEqual(schema['properties']['path']['enum'],['intervals.py'])
        self.assertEqual(schema['properties']['content'],{'type':'string'})
        from copy import deepcopy
        tampered=deepcopy(self.bound)
        tampered['spec_sha256']='0'*64
        with self.assertRaises(ValueError):
            self.api.bound_output_schema(tampered)

    def test_0166_version_exact_budget_denial_and_binary_provenance(self):
        from dataclasses import replace
        from unittest.mock import patch
        import time
        now=int(time.time())
        result=self.peer(server_version='0.166.0',client_version='0.166.0').inspect()
        self.assertEqual((result['version'],result['auth_type']),('0.166.0','chatgpt'))
        with self.assertRaisesRegex(self.api.ProtocolError,'SERVER_VERSION_MISMATCH'):
            self.peer(server_version='0.160.1',client_version='0.166.0').inspect()
        runtime=self.api.Runtime(self.api.RELEASE_0166_PATH,self.root,
            'b'*40,'c'*32,'test-model',self.api.RELEASE_0166_SHA256,
            now-1,now+60,'operator_acknowledged_acceptance_only',cli_version='0.166.0')
        self.assertIs(runtime.validate(now=now),runtime)
        self.assertIs(self.api.hard_generation_budget_available(runtime),False)
        for bad in (replace(runtime,native_sha256='f'*64),
                    replace(runtime,cli_version='0.167.0'),
                    replace(runtime,cli_path=self.root/'codex-x86_64-unknown-linux-musl')):
            with self.assertRaisesRegex(ValueError,'APPSERVER_GRANT_NOT_VALID'):
                bad.validate(now=now)
        fake=self.root/'codex-x86_64-unknown-linux-musl'
        fake.write_bytes(b'not-the-release-binary');fake.chmod(0o700)
        with patch('codex_provider._private_root',return_value=True), \
             patch.object(self.api.codex_native,'select',return_value=(fake,'NATIVE_ELF')) as select, \
             patch.object(self.api.subprocess,'Popen') as process:
            with self.assertRaisesRegex(ValueError,'OFFICIAL_RELEASE_0166_NOT_VERIFIED'):
                self.api.launch(fake,self.root,expected_sha256=self.api.RELEASE_0166_SHA256,
                                cli_version='0.166.0')
            select.assert_not_called()
            with patch.object(self.api,'_trusted_release_0166',return_value=True):
                with self.assertRaisesRegex(ValueError,'NATIVE_HASH_CHANGED'):
                    self.api.launch(fake,self.root,expected_sha256=self.api.RELEASE_0166_SHA256,
                                    cli_version='0.166.0')
            process.assert_not_called()

    def test_0177_exact_protocol_version_and_unverified_budget(self):
        from dataclasses import replace
        from unittest.mock import patch
        import time
        now=int(time.time())
        result=self.peer(server_version='0.177.3',client_version='0.177.3').inspect()
        self.assertEqual((result['version'],result['auth_type']),('0.177.3','chatgpt'))
        with self.assertRaisesRegex(self.api.ProtocolError,'SERVER_VERSION_MISMATCH'):
            self.peer(server_version='0.166.0',client_version='0.177.3').inspect()
        runtime=self.api.Runtime(self.api.RELEASE_0177_PATH,self.root,
            'b'*40,'c'*32,'test-model',self.api.RELEASE_0177_SHA256,
            now-1,now+60,'operator_acknowledged_acceptance_only',cli_version='0.177.3')
        self.assertIs(runtime.validate(now=now),runtime)
        self.assertFalse(self.api.hard_generation_budget_available(runtime))
        for bad in (replace(runtime,native_sha256='f'*64),
                    replace(runtime,cli_version='0.177.4'),
                    replace(runtime,cli_path=self.root/'codex-x86_64-unknown-linux-musl')):
            with self.assertRaisesRegex(ValueError,'APPSERVER_GRANT_NOT_VALID'):
                bad.validate(now=now)
        # Even with a synthetically valid grant, generation remains blocked.
        from types import SimpleNamespace
        task=SimpleNamespace(kind=ai_software.KIND,parent_sha='b'*40,
            external_grant_id='c'*32,max_cost_cents=0,timeout_seconds=120)
        with patch.object(self.api,'launch') as launch:
            self.assertEqual(self.api.execute(task,runtime),
                {'status':'BLOCKED','reason':'APPSERVER_HARD_BUDGET_UNAVAILABLE'})
            launch.assert_not_called()

    def test_0177_native_custody_and_hash_reject_before_launch(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import stat
        fake=self.root/'codex-x86_64-unknown-linux-musl'
        fake.write_bytes(b'not-the-release-binary');fake.chmod(0o700)
        with patch('codex_provider._private_root',return_value=True), \
             patch.object(self.api.codex_native,'select',return_value=(fake,'NATIVE_ELF')) as select, \
             patch.object(self.api.subprocess,'Popen') as process:
            with self.assertRaisesRegex(ValueError,'OFFICIAL_RELEASE_0177_NOT_VERIFIED'):
                self.api.launch(fake,self.root,expected_sha256=self.api.RELEASE_0177_SHA256,
                                cli_version='0.177.3')
            select.assert_not_called()
            with patch.object(self.api,'_trusted_release_0177',return_value=True):
                with self.assertRaisesRegex(ValueError,'NATIVE_HASH_CHANGED'):
                    self.api.launch(fake,self.root,expected_sha256=self.api.RELEASE_0177_SHA256,
                                    cli_version='0.177.3')
            process.assert_not_called()
        def metadata(path):
            return SimpleNamespace(st_uid=0,st_mode=(stat.S_IFREG if path==fake else stat.S_IFDIR)|0o755,st_nlink=1)
        with patch.object(self.api,'RELEASE_0177_PATH',fake):
            with patch.object(Path,'lstat',autospec=True,side_effect=metadata):
                self.assertTrue(self.api._trusted_release_0177(fake))
            for bad in (fake,self.root):
                def altered(path):
                    m=metadata(path)
                    if path==bad:m.st_uid=1000
                    return m
                with patch.object(Path,'lstat',autospec=True,side_effect=altered):
                    self.assertFalse(self.api._trusted_release_0177(fake))

    def test_0177_unsafe_effective_policy_is_still_denied(self):
        for mode in ('unsafe_effective_full','unsafe_effective_network',
                     'unsafe_effective_external','unsafe_effective_write'):
            with self.subTest(mode=mode):
                result=self.peer(mode=mode,server_version='0.177.3',
                    client_version='0.177.3').run(self.bound,'test-model',self.root)
                self.assertEqual(result,{'status':'FAILED','reason':'EFFECTIVE_POLICY_MISMATCH'})

    def test_0166_release_path_ancestry_provenance(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import stat
        release=self.root/'codex-x86_64-unknown-linux-musl'
        def metadata(path, *, bad=None, bad_mode=None, uid=0):
            mode=(stat.S_IFREG|0o755) if path==release else (stat.S_IFDIR|0o755)
            if path==bad:
                mode=bad_mode
            return SimpleNamespace(st_uid=uid,st_mode=mode,st_nlink=1)
        with patch.object(self.api,'RELEASE_0166_PATH',release):
            with patch.object(Path,'lstat',autospec=True,side_effect=metadata):
                self.assertTrue(self.api._trusted_release_0166(release))
            for point in (release,self.root):
                with self.subTest(point=str(point)):
                    with patch.object(Path,'lstat',autospec=True,
                                      side_effect=lambda p:metadata(p,bad=point,bad_mode=stat.S_IFLNK|0o777)):
                        self.assertFalse(self.api._trusted_release_0166(release))
            with patch.object(Path,'lstat',autospec=True,
                              side_effect=lambda p:metadata(p,uid=1000)):
                self.assertFalse(self.api._trusted_release_0166(release))
            with patch.object(Path,'lstat',autospec=True,
                              side_effect=lambda p:metadata(p,bad=self.root,bad_mode=stat.S_IFDIR|0o775)):
                self.assertFalse(self.api._trusted_release_0166(release))
            self.assertFalse(self.api._trusted_release_0166(self.root/'other'))

    def test_0166_rejects_unsafe_effective_sandbox_policies(self):
        # An externalSandbox is NOT equivalent to managed read-only: upstream
        # treats its filesystem policy as unrestricted. Never accept downgrade.
        for mode in ('unsafe_effective_external','unsafe_effective_full',
                     'unsafe_effective_network','unsafe_effective_write'):
            with self.subTest(mode=mode):
                result=self.peer(mode=mode,server_version='0.166.0',
                                 client_version='0.166.0').run(
                    self.bound,'test-model','/tmp')
                self.assertEqual(result['status'],'FAILED')
                self.assertEqual(result['reason'],'EFFECTIVE_POLICY_MISMATCH')
                self.assertNotIn('candidate',result)

    def test_real_handshake_account_without_generation(self):
        client=self.peer();result=client.inspect()
        self.assertTrue(result['authenticated'])
        self.assertEqual(result['auth_type'],'chatgpt')
        self.assertNotIn('not-retained',json.dumps(result))

    def test_start_status_usage_and_original_interval_artifact(self):
        stages=[];result=self.peer().run(self.bound,'test-model','/tmp',progress=stages.append)
        self.assertEqual(result['status'],'SUCCEEDED')
        self.assertEqual(result['candidate']['files'][0]['content'],SOURCE)
        self.assertEqual(result['usage']['output_tokens'],100)
        self.assertIn('RUNNING',stages)

    def test_cancel_uses_interrupt_and_does_not_report_success(self):
        event=threading.Event()
        result=self.peer('cancel').run(self.bound,'test-model','/tmp',cancel=event,
                                      progress=lambda s:event.set() if s=='RUNNING' else None)
        self.assertEqual(result['status'],'CANCELLED')
        self.assertTrue(result['interrupt_confirmed'])

    def test_timeout_is_bounded_and_never_returns_artifact(self):
        result=self.peer('hang').run(self.bound,'test-model','/tmp')
        self.assertEqual(result['status'],'TIMED_OUT')
        self.assertNotIn('candidate',result)

    def test_protocol_and_tool_failures_are_closed_and_sanitized(self):
        for mode in ('wrong_id','tool_request','tool_item','oversize','bad_json',
                     'wrong_thread','duplicate','bad_answer','no_usage','failed'):
            with self.subTest(mode=mode):
                result=self.peer(mode).run(self.bound,'test-model','/tmp')
                self.assertNotEqual(result['status'],'SUCCEEDED')
                self.assertNotIn('candidate',result)
                self.assertNotIn('PRIVATE_ERROR',json.dumps(result))
                self.assertNotIn('MUST_NOT_ESCAPE',json.dumps(result))

    def test_reply_before_started_is_supported(self):
        result=self.peer('reply_first').run(self.bound,'test-model','/tmp')
        self.assertEqual(result['status'],'SUCCEEDED')

    def test_authority_expiring_during_handshake_prevents_turn_start(self):
        def expired():raise ValueError('expired')
        result=self.peer('ok').run(self.bound,'test-model','/tmp',before_turn=expired)
        self.assertEqual(result['reason'],'AUTH_EXPIRED_OR_CHANGED_BEFORE_TURN')
        self.assertNotIn('candidate',result)

    def test_cancellation_during_sandbox_gate_never_starts_turn(self):
        event=threading.Event()
        result=self.peer().run(self.bound,'test-model','/tmp',cancel=event,before_turn=event.set)
        self.assertEqual(result['reason'],'CANCEL_BEFORE_TURN')
        self.assertFalse(result['interrupt_confirmed'])

class OwnerAppServerTests(unittest.TestCase):
    def setUp(self):
        from test_codex_jobs import CodexOwnerTests
        import codex_appserver
        import codex_jobs
        import jotasks
        import time
        from unittest.mock import patch
        CodexOwnerTests.setUp(self)
        self.api=codex_appserver
        self.bound=ai_software.request('a'*32,self.parent)
        self.task=codex_jobs.Task('a'*32,self.parent,kind=ai_software.KIND,
                                  external_grant_id='e'*32,timeout_seconds=120)
        self.runtime=codex_appserver.Runtime(self.cli,self.root,self.parent,'e'*32,
            'test-model','f'*64,int(time.time())-1,int(time.time())+300,
            token_limit_policy='operator_acknowledged_acceptance_only')
        self.mode='ok';self.launches=0
        def launch(*args,**kwargs):
            self.launches+=1
            client=AppServerTests.peer(self,self.mode)
            client.selector.close()
            return client.proc
        # All successful owner/protocol fixtures below simulate an approved
        # bounded provider; production pinned Codex has NO such evidence.
        budget=patch.object(codex_appserver,'hard_generation_budget_available',return_value=True)
        budget.start();self.addCleanup(budget.stop)
        sandbox=patch.object(codex_appserver,'sandbox_available',return_value=True)
        sandbox.start();self.addCleanup(sandbox.stop)
        # Existing AppServer cases use a mocked protocol peer. Never run bwrap
        # or arbitrary model text from these tests on the actual host.
        import intervals_functional
        functional=patch.object(intervals_functional,'run',
            return_value={'functional_tests':'BLOCKED',
                          'functional_reason':'FUNCTIONAL_SANDBOX_UNAVAILABLE'})
        functional.start();self.addCleanup(functional.stop)
        gate=patch.object(codex_appserver,'launch',side_effect=launch)
        gate.start();self.addCleanup(gate.stop)
        wiring=patch.multiple(jotasks,APP_SERVER_RUNTIME=self.runtime,
                              CODEX_RUNTIME=None,LOCAL_SMOKE_RUNTIME=None,DELIVERY_RUNTIME=None,
                              RUNNER_OWNER=None)
        wiring.start();self.addCleanup(wiring.stop)

    def run_job(self):
        import jotasks
        job=jotasks.queue_codex_task(self.task)
        self.assertTrue(jotasks.run_next())
        return job,jotasks.list_jobs()[0],json.loads(jotasks.list_jobs()[0]['result'])

    def test_owner_private_control_queue_result_and_idempotent_restart(self):
        import jotasks
        import control
        msg=dict(action='queue',kind=control.SOFTWARE_KIND,title='',priority=50,
                 repeat_seconds=0,request_id=self.task.request_id)
        job=control.enqueue(msg,jotasks.route_control_job)
        self.assertEqual(control.enqueue(msg,jotasks.route_control_job),job)
        self.assertTrue(jotasks.run_next())
        before=jotasks.list_jobs()[0];result=json.loads(before['result'])
        self.assertEqual((before['status'],before['last_outcome']),('paused','validation_pending'))
        self.assertEqual(result['phase'],'VALIDATION_REQUIRED')
        self.assertEqual(result['files'][0]['content'],SOURCE)
        self.assertEqual(result['delivery_status'],'NOT_DELIVERED')
        self.assertEqual(result['functional_tests'],'BLOCKED')
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['result'],before['result'])
        with jotasks.db() as db:db.execute("UPDATE jobs SET status='queued' WHERE id=?",(job,))
        self.assertTrue(jotasks.run_next())
        self.assertEqual(jotasks.list_jobs()[0]['result'],before['result'])
        self.assertEqual(self.launches,1)
        with self.assertRaisesRegex(ValueError,'EXTERNAL_GRANT_CONSUMED'):
            jotasks.queue_codex_task(__import__('dataclasses').replace(self.task,request_id='c'*32))

    def test_successful_isolated_functional_receipt_still_blocks_review_delivery(self):
        import jotasks
        import intervals_functional
        from unittest.mock import patch
        receipt={'functional_tests':'PASSED',
                 'functional_reason':'FUNCTIONAL_157_CASES',
                 'functional_receipt':dict(functional_pass=True,cases=157)}
        with patch.object(intervals_functional,'run',return_value=receipt) as run:
            _,row,result=self.run_job()
        self.assertEqual(row['status'],'paused')
        self.assertEqual(result['phase'],'VALIDATION_REQUIRED')
        self.assertEqual(result['reason'],'APPSERVER_FUNCTIONAL_PASSED_DELIVERY_GATES_PENDING')
        self.assertEqual(result['functional_tests'],'PASSED')
        self.assertEqual(result['independent_review'],'NOT_RUN')
        self.assertEqual(result['delivery_status'],'NOT_DELIVERED')
        self.assertEqual(result['functional_receipt']['cases'],157)
        run.assert_called_once()
        self.assertFalse(jotasks.run_next())

    def _rejected_functional_receipt(self):
        import hashlib, intervals_functional
        return dict(functional_tests='FAILED',functional_reason='FUNCTIONAL_TEST_REJECTED',
            functional_receipt=dict(schema='jotasks-functional-gate-v1',
                task_id=self.task.request_id,parent_sha=self.task.parent_sha,
                verifier_sha256=intervals_functional.VERIFIER_SHA256,
                source_sha256=hashlib.sha256(SOURCE.encode()).hexdigest(),
                functional_pass=False,error_class='AssertionError'))

    def test_owner_registers_rejection_atomically_and_survives_restart(self):
        import jotasks, intervals_functional, codex_jobs
        from unittest.mock import patch
        with patch.object(intervals_functional,'run',return_value=self._rejected_functional_receipt()):
            job,row,result=self.run_job()
        self.assertEqual(row['status'],'paused')
        self.assertEqual(result['functional_tests'],'FAILED')
        def stored():
            with jotasks.db() as conn:
                return [dict(r) for r in conn.execute('SELECT * FROM codex_correction_drafts')]
        first=stored()
        self.assertEqual(len(first),1)
        self.assertEqual(first[0]['job_id'],job)
        self.assertEqual(first[0]['request_id'],self.task.request_id)
        self.assertEqual(first[0]['state'],'BLOCKED_NO_EXECUTION')
        self.assertEqual(first[0]['attempts'],0)
        draft=json.loads(first[0]['draft_json'])
        self.assertFalse(draft['execution_authorized'])
        self.assertEqual(draft['repair_iterations_authorized'],0)
        self.assertNotIn(SOURCE,first[0]['draft_json'])
        self.assertNotIn('external_grant_id',first[0]['draft_json'])
        self.assertEqual(draft['draft_sha256'],first[0]['draft_sha256'])
        for _ in range(3):
            jotasks.init(recover_running=True)
            with jotasks.db() as conn:
                conn.execute('BEGIN IMMEDIATE')
                self.assertEqual(codex_jobs.register_correction_draft(conn,job,jotasks.now()),first[0]['draft_sha256'])
            self.assertEqual(stored(),first)
            self.assertFalse(jotasks.run_next())
        self.assertEqual(self.launches,1)
        self.assertEqual(len(jotasks.list_jobs()),1)

    def test_registration_failure_rolls_back_rejection_and_preserves_checkpoint(self):
        import sqlite3, jotasks, intervals_functional
        from unittest.mock import patch
        # An insert failure must not commit a partially registered rejection.
        with jotasks.db() as conn:
            conn.execute("""CREATE TRIGGER reject_draft BEFORE INSERT ON codex_correction_drafts
                BEGIN SELECT RAISE(ABORT,'synthetic storage failure'); END""")
        with patch.object(intervals_functional,'run',return_value=self._rejected_functional_receipt()):
            job,row,result=self.run_job()
        self.assertEqual(row['status'],'paused')
        self.assertEqual(result['reason'],'APPSERVER_CANDIDATE_SAVED')
        self.assertEqual(result['functional_tests'],'NOT_RUN')
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],0)
            conn.execute('DROP TRIGGER reject_draft')
        with patch.object(intervals_functional,'run',return_value=self._rejected_functional_receipt()) as verifier:
            jotasks.init(recover_running=True)
            self.assertTrue(jotasks.run_next())
            self.assertFalse(jotasks.run_next())
            verifier.assert_called_once()
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_correction_drafts').fetchone()[0],1)
        self.assertEqual(self.launches,1)

    def _interrupt_local_verification(self):
        import jotasks, intervals_functional
        from unittest.mock import patch
        with patch.object(intervals_functional, 'run', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_job()
        row = jotasks.list_jobs()[0]
        self.assertEqual(row['status'], 'paused')
        value = json.loads(row['result'])
        self.assertEqual(value['reason'], 'APPSERVER_CANDIDATE_SAVED')
        self.assertEqual(value['functional_tests'], 'NOT_RUN')
        self.assertEqual(value['files'][0]['content'], SOURCE)
        self.assertEqual(value['delivery_status'], 'NOT_DELIVERED')
        self.assertEqual(self.launches, 1)
        return row

    def test_durable_candidate_recovers_local_validation_without_generation(self):
        import jotasks, intervals_functional
        from unittest.mock import patch
        before = self._interrupt_local_verification()
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['result'], before['result'])
        receipt = {'functional_tests':'PASSED',
                   'functional_reason':'FUNCTIONAL_157_CASES',
                   'functional_receipt':dict(functional_pass=True,cases=157)}
        with patch.object(intervals_functional,'run',return_value=receipt) as verifier:
            self.assertTrue(jotasks.run_next())
            self.assertFalse(jotasks.run_next())
        verifier.assert_called_once()
        after = json.loads(jotasks.list_jobs()[0]['result'])
        self.assertEqual(after['files'], json.loads(before['result'])['files'])
        self.assertEqual(after['functional_tests'],'PASSED')
        self.assertEqual(after['delivery_status'],'NOT_DELIVERED')
        self.assertEqual(self.launches,1)

    def test_interrupted_recovery_is_not_replayed(self):
        import jotasks, intervals_functional
        from unittest.mock import patch
        self._interrupt_local_verification()
        jotasks.init(recover_running=True)
        with patch.object(intervals_functional,'run',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                jotasks.run_next()
        row = jotasks.list_jobs()[0]
        self.assertEqual(json.loads(row['result'])['reason'],
                         'APPSERVER_VALIDATION_RETRY_CLAIMED')
        jotasks.init(recover_running=True)
        with patch.object(intervals_functional,'run') as verifier:
            self.assertFalse(jotasks.run_next())
            verifier.assert_not_called()
        self.assertEqual(jotasks.list_jobs()[0]['result'], row['result'])
        self.assertEqual(self.launches,1)

    def test_expired_or_conflicting_checkpoint_never_starts_local_verifier(self):
        import jotasks, intervals_functional, time
        from dataclasses import replace
        from unittest.mock import patch
        row = self._interrupt_local_verification()
        jotasks.init(recover_running=True)
        with patch.object(intervals_functional,'run') as verifier:
            with patch.object(jotasks,'APP_SERVER_RUNTIME',
                              replace(self.runtime,expires_at=int(time.time())-1)):
                self.assertFalse(jotasks.run_next())
            with jotasks.db() as conn:
                conn.execute("UPDATE jobs SET result=? WHERE id=?",('changed',row['id']))
            self.assertFalse(jotasks.run_next())
            verifier.assert_not_called()
        self.assertEqual(self.launches,1)

    def test_cancel_during_or_after_saved_candidate_prevents_recovery(self):
        import jotasks, intervals_functional
        from unittest.mock import patch
        row = self._interrupt_local_verification()
        self.assertTrue(jotasks.cancel_codex_task(row['id']))
        jotasks.init(recover_running=True)
        with patch.object(intervals_functional,'run') as verifier:
            self.assertFalse(jotasks.run_next())
            verifier.assert_not_called()
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')
        self.assertEqual(self.launches,1)

    def test_cancel_marker_survives_interrupted_verifier(self):
        import jotasks, intervals_functional
        from unittest.mock import patch
        def interrupted(*args, **kwargs):
            self.assertTrue(jotasks.cancel_codex_task(jotasks.list_jobs()[0]['id']))
            raise KeyboardInterrupt
        with patch.object(intervals_functional,'run',side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                self.run_job()
        jotasks.init(recover_running=True)
        self.assertEqual(jotasks.list_jobs()[0]['status'],'cancelled')
        with patch.object(intervals_functional,'run') as verifier:
            self.assertFalse(jotasks.run_next())
            verifier.assert_not_called()
        self.assertEqual(self.launches,1)

    def test_missing_expired_or_smoke_authority_never_launches(self):
        import jotasks,codex_jobs,time
        from dataclasses import replace
        from unittest.mock import patch
        for runtime in (None,codex_jobs.Runtime(self.cli,self.root,self.source),
                        replace(self.runtime,expires_at=int(time.time())-1)):
            with self.subTest(runtime=type(runtime).__name__),patch.object(jotasks,'APP_SERVER_RUNTIME',runtime):
                self.run_job()
                self.assertEqual(self.launches,0)
                with jotasks.db() as db:
                    db.execute('DELETE FROM codex_tasks');db.execute('DELETE FROM jobs')
                    db.execute('DELETE FROM codex_external_grants')

    def test_unbounded_provider_rejected_at_control_before_grant_consumption(self):
        import jotasks,control
        from unittest.mock import patch
        msg=dict(action='queue',kind=control.SOFTWARE_KIND,title='',priority=50,
                 repeat_seconds=0,request_id=self.task.request_id)
        with patch.object(self.api,'hard_generation_budget_available',return_value=False):
            with self.assertRaisesRegex(ValueError,'APPSERVER_HARD_BUDGET_UNAVAILABLE'):
                control.enqueue(msg,jotasks.route_control_job)
        self.assertEqual(jotasks.list_jobs(),[])
        with jotasks.db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM codex_external_grants').fetchone()[0],0)
        self.assertEqual(self.launches,0)

    def test_existing_queued_unbounded_task_blocks_before_provider_launch(self):
        from unittest.mock import patch
        with patch.object(self.api,'hard_generation_budget_available',return_value=False):
            _,row,result=self.run_job()
        self.assertEqual(row['status'],'failed')
        self.assertEqual(result['phase'],'BLOCKED')
        self.assertEqual(result['reason'],'APPSERVER_HARD_BUDGET_UNAVAILABLE')
        self.assertFalse(result['model_call_verified'])
        self.assertNotIn('files',result)
        self.assertEqual(self.launches,0)

    def test_positive_sandbox_gate_blocks_even_without_a_warning(self):
        from unittest.mock import patch
        with patch.object(self.api,'sandbox_available',return_value=False):
            _,row,result=self.run_job()
        self.assertEqual(result['reason'],'SANDBOX_CAPABILITY_UNAVAILABLE')
        self.assertNotIn('files',result)
        self.assertFalse(result['model_call_verified'])

    def test_restart_abandons_inflight_without_replay(self):
        import jotasks
        job=jotasks.queue_codex_task(self.task)
        with jotasks.db() as db:
            db.execute("UPDATE jobs SET status='running' WHERE id=?",(job,))
            db.execute("UPDATE codex_tasks SET phase='RUNNING' WHERE job_id=?",(job,))
        jotasks.init(recover_running=True)
        self.assertEqual(json.loads(jotasks.list_jobs()[0]['result'])['reason'],'OWNER_RESTART_NO_REPLAY')
        self.assertFalse(jotasks.run_next());self.assertEqual(self.launches,0)

    def test_cancel_before_start_and_durable_cancel_during_run(self):
        import jotasks,codex_jobs
        from unittest.mock import patch
        job=jotasks.queue_codex_task(self.task)
        self.assertTrue(jotasks.cancel_codex_task(job));self.assertFalse(jotasks.run_next())
        self.assertEqual(self.launches,0)
        with jotasks.db() as db:
            db.execute('DELETE FROM codex_tasks');db.execute('DELETE FROM jobs')
            db.execute('DELETE FROM codex_external_grants')
        self.mode='cancel'
        original=self.api.Client.notification
        def notification(client,event):
            original(client,event)
            if event['method']=='turn/started':jotasks.cancel_codex_task(jotasks.list_jobs()[0]['id'])
        with patch.object(self.api.Client,'notification',notification):
            _,_,result=self.run_job()
        self.assertEqual(result['phase'],'CANCELLED')
        self.assertTrue(result['interrupt_confirmed'])
        self.assertNotIn('files',result)
        self.assertFalse(codex_jobs._ACTIVE)

    def test_timeout_and_malformed_provider_are_persisted_not_delivered(self):
        from dataclasses import replace
        import jotasks
        from unittest.mock import patch
        for mode in ('hang','bad_answer','failed','tool_request'):
            self.mode=mode
            self.task=replace(self.task,timeout_seconds=1)
            with self.subTest(mode=mode),patch.object(jotasks,'APP_SERVER_RUNTIME',replace(self.runtime,timeout_seconds=1)):
                _,row,result=self.run_job()
                self.assertEqual(row['status'],'failed')
                self.assertNotIn('files',result)
                self.assertEqual(result['delivery_status'],'NOT_DELIVERED')
                with jotasks.db() as db:
                    db.execute('DELETE FROM codex_tasks');db.execute('DELETE FROM jobs')
                    db.execute('DELETE FROM codex_external_grants')

class GrantTests(unittest.TestCase):
    def test_missing_invalid_expired_and_unsafe_config_fail_closed(self):
        import codex_appserver as api,time
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/'codex-appserver.json'
            self.assertIsNone(api.load(root,root))
            grant=dict(schema='jotasks-codex-appserver-grant-v1',approved=True,
                allowed_task=ai_software.KIND,model_calls=1,max_cost_cents=0,
                parent_sha='b'*40,grant_id='e'*32,model='test-model',native_sha256='f'*64,
                approved_at=int(time.time())-1,expires_at=int(time.time())+300,
                token_limit_policy='operator_acknowledged_acceptance_only')
            p.write_text(json.dumps(grant));p.chmod(0o600)
            self.assertEqual(api.load(root,root).grant_id,'e'*32)
            for key,value in [('model_calls',True),('max_cost_cents',False),('approved',False),
                              ('expires_at',0),('token_limit_policy','hard_cap_verified'),
                              ('allowed_task','software_smoke'),('arbitrary_prompt','bad')]:
                with self.subTest(key=key):
                    p.write_text(json.dumps({**grant,key:value}));p.chmod(0o600)
                    with self.assertRaises((TypeError,ValueError)):api.load(root,root)
            p.write_text(json.dumps(grant));p.chmod(0o644)
            with self.assertRaises(ValueError):api.load(root,root)
            p.unlink();p.symlink_to(root/'absent')
            # A dangling symlink never supplies authority.
            self.assertIsNone(api.load(root,root))

    def test_bad_appserver_grant_cannot_fall_back_to_local_smoke(self):
        import jotasks,control
        from unittest.mock import patch
        with patch.multiple(jotasks,APP_SERVER_CONFIGURED=True,APP_SERVER_RUNTIME=None):
            with self.assertRaisesRegex(ValueError,'App Server not authorized'):
                jotasks.route_control_job(control.SOFTWARE_KIND,'',50,0,
                    origin='jocontrol',source_ref='jocontrol:'+'a'*32)

if __name__=='__main__':unittest.main()
