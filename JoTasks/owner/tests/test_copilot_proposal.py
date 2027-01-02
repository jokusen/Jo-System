"""Synthetic event fixtures for the observed native Copilot CLI protocol."""
import copy
import json
import unittest
import copilot_proposal as p

PROMPT = 'Review the exact supplied public source; return JSON only.'
SESSION = 'synthetic-session'
TURN = 'synthetic-turn'
INTERACTION = 'synthetic-interaction'
MESSAGE = 'synthetic-message'
MODEL = 'synthetic-auto-model'
ANSWER = {'status':'ready','paths':['tests/test_existing.py'],'reason':''}


def fixture():
    def e(kind, **data):return {'type':kind,'data':data}
    return [e('session.start',version=1,copilotVersion='1.0.129',producer='copilot-agent',sessionId=SESSION),
            e('session.model_change',newModel=MODEL), e('commands.changed',commands=[]),
            e('session.mcp_servers_loaded',servers=[{'name':'github-mcp-server','status':'disabled'}]),
            e('session.tools_updated',model=MODEL), e('instruction.update'),
            e('user.message',content=PROMPT,turnId=TURN,interactionId=INTERACTION,messageId=MESSAGE),
            e('assistant.turn_start',turnId=TURN,interactionId=INTERACTION,agentMode='interactive'),
            e('model.call_start',turnId=TURN,model=MODEL),
            e('model.call_finished',turnId=TURN,interactionId=INTERACTION,outcome='success',containsBuiltInFileEditRequest=False),
            e('assistant.message',content=json.dumps(ANSWER),phase='final_answer',providerId='copilot',model=MODEL,
              toolRequests=[],interactionId=INTERACTION,originatingMessageId=MESSAGE),
            e('assistant.reasoning'),e('model.call_final_result',model=MODEL,isByok=False,result='success'),
            e('assistant.turn_end',turnId=TURN),e('session.usage_checkpoint',totalNanoAiu=100,totalPremiumRequests=1),
            e('assistant.idle'),{'type':'result','sessionId':SESSION,'exitCode':0,
                               'usage':{'codeChanges':{'linesAdded':0,'linesRemoved':0,'filesModified':[]}}}]


def raw(rows):return ('\n'.join(json.dumps(e) for e in rows)+'\n').encode()


class CopilotProposalTests(unittest.TestCase):
    def event(self, rows, kind):return next(r for r in rows if r['type']==kind).get('data',next(r for r in rows if r['type']==kind))

    def parse(self, rows=None, **kw):return p.parse(0,raw(fixture() if rows is None else rows),b'',PROMPT,**kw)

    def test_exact_native_proposal_only(self):
        x=self.parse();self.assertEqual(x,ANSWER)
        self.assertNotIn('sessionId',x)

    def test_fixed_command_no_tools_or_auto_update_and_no_model_override(self):
        argv=p.argv(PROMPT)
        self.assertTrue(argv)
        self.assertEqual(argv[0],'/payload/copilot')
        self.assertEqual(argv[-2:],('-p',PROMPT))
        for arg in ('--disable-builtin-mcps','--no-custom-instructions','--no-auto-update','--no-ask-user','--available-tools=ask_user','--deny-tool=ask_user','--output-format=json'):
            self.assertIn(arg,argv)
        for flag in ('--allow-all-tools','--trust-folder','--autopilot','--model'):
            self.assertFalse(any(x.startswith(flag) for x in argv))

    def test_corrupted_binding_or_paid_path_fails_closed(self):
        for kind,key,value in [('session.start','copilotVersion','different'),('user.message','content','other'),
                               ('assistant.message','originatingMessageId','other'),('assistant.message','interactionId','other'),
                               ('assistant.message','providerId','unknown'),('assistant.message','model','other'),
                               ('model.call_final_result','isByok',True),('model.call_final_result','result','error'),
                               ('result','sessionId','other'),('result','exitCode',1),('model.call_finished','turnId','other'),
                               ('model.call_finished','outcome','error')]:
            with self.subTest(kind=kind,key=key):
                rows=fixture();self.event(rows,kind)[key]=value
                with self.assertRaises(ValueError):self.parse(rows)

    def test_tool_or_file_activity_is_rejected(self):
        for kind,key,value in [('assistant.message','toolRequests',[{'name':'bash'}]),
                               ('model.call_finished','containsBuiltInFileEditRequest',True),
                               ('session.mcp_servers_loaded','servers',[{'name':'external','status':'connected'}])]:
            with self.subTest(kind=kind):
                rows=fixture();self.event(rows,kind)[key]=value
                with self.assertRaises(ValueError):self.parse(rows)
        rows=fixture();rows[-1]['usage']['codeChanges']['filesModified']=['private.txt']
        with self.assertRaises(ValueError):self.parse(rows)
        rows=fixture();rows.insert(-1,{'type':'tool.execution_start','data':{}})
        with self.assertRaises(ValueError):self.parse(rows)

    def test_incomplete_duplicate_unknown_or_invalid_json_rejected(self):
        for kind in ('assistant.message','model.call_start','result','session.mcp_servers_loaded'):
            rows=fixture();rows=[r for r in rows if r['type']!=kind]
            with self.subTest(missing=kind),self.assertRaises(ValueError):self.parse(rows)
        rows=fixture();rows.insert(-1,copy.deepcopy(next(r for r in rows if r['type']=='model.call_start')))
        with self.assertRaises(ValueError):self.parse(rows)
        rows=fixture();self.event(rows,'assistant.message')['content']='{"status":"ready","status":"unsupported"}'
        with self.assertRaises(ValueError):self.parse(rows)
        for rc,stdout,stderr in ((1,raw(fixture()),b''),(0,raw(fixture()),b'error'),(0,b'{}\n',b''),(0,b'x'*1048577,b'')):
            with self.subTest(rc=rc,stdout_len=len(stdout)),self.assertRaises(ValueError):p.parse(rc,stdout,stderr,PROMPT)
