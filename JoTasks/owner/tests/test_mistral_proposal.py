"""Synthetic Vibe CLI 3.2.10 proposal records."""
import copy
import json
import unittest

import mistral_proposal as p

SESSION = 'b46adc6b-9371-4274-97c0-6a74289e91f6'
PROMPT = 'Review the provided public source; return one JSON object.'
TURN = 'synthetic-turn'
ANSWER = {'status': 'ready', 'paths': ['tests/test_existing.py']}


def fixture():
    def row(kind, entry, **fields):
        return dict(type=kind, id=entry, sessionId=SESSION, turnId=TURN,
                    inputEntryId=None if entry == 'user' else 'user',
                    relatedEntryId=None, generationStatus='completed',
                    createdAt='synthetic', updatedAt='synthetic', **fields)
    return [
        row('message', 'user', role='user', source='turn_start', outcome=None,
            content=[{'type': 'text', 'text': PROMPT}], userDisplayContent=None),
        row('reasoning', 'reasoning', outcome={'type': 'committed'},
            summary='synthetic', text='synthetic reasoning not returned'),
        row('message', 'answer', role='assistant', source='harness',
            outcome={'type': 'committed'},
            content=[{'type': 'text', 'text': json.dumps(ANSWER)}],
            userDisplayContent=None),
    ]


def raw(rows):
    return json.dumps(rows).encode()


class MistralProposalTests(unittest.TestCase):
    def parse(self, rows=None, stderr=b''):
        return p.parse(0, raw(fixture() if rows is None else rows), stderr, PROMPT, SESSION)

    def test_exact_native_turn(self):
        self.assertEqual(self.parse(), ANSWER)
        self.assertEqual(self.parse(stderr=p.KEYRING_NOTICE), ANSWER)
        self.assertEqual(self.parse([fixture()[0], fixture()[2]]), ANSWER)

    def test_fixed_tool_free_argv(self):
        args = p.argv(PROMPT, SESSION)
        self.assertEqual(args[0], '/payload/vibe')
        for pair in (('--session-id', SESSION), ('--prompt', PROMPT), ('--output', 'json'),
                     ('--disabled-tools', '*'), ('--approval-policy', 'ask'),
                     ('--max-turns', '1')):
            self.assertTrue(any(args[i:i+2] == pair for i in range(len(args)-1)))
        for flag in ('--trust', '--auto-approve', '--model', '--resume', '--add-dir'):
            self.assertNotIn(flag, args)

    def test_rejects_mismatched_session_turn_prompt_or_message(self):
        for index, key, value in ((0,'content',[{'type':'text','text':'other'}]),
                                  (1,'sessionId','other'), (2,'sessionId','other'),
                                  (1,'turnId','other'), (2,'turnId','other'),
                                  (1,'inputEntryId','other'), (2,'inputEntryId','other'),
                                  (2,'id','reasoning'), (2,'relatedEntryId','other'),
                                  (2,'source','other'), (2,'generationStatus','pending'),
                                  (2,'outcome',{'type':'aborted'}), (0,'role','assistant')):
            with self.subTest(index=index,key=key):
                rows=fixture(); rows[index][key]=value
                with self.assertRaises(ValueError): self.parse(rows)

    def test_rejects_tools_extra_outputs_and_unknown_fields(self):
        rows=fixture()
        for bad in ([rows[0], {'type':'tool_call'}, rows[2]],
                    rows+[copy.deepcopy(rows[2])],
                    [rows[0], rows[2], rows[1]]):
            with self.assertRaises(ValueError): self.parse(bad)
        for key,value in (('toolCalls',[{'name':'bash'}]),
                          ('content',[{'type':'tool_call','name':'bash'}]),
                          ('content',[{'type':'text','text':'{}'},{'type':'text','text':'{}'}])):
            rows=fixture(); rows[2][key]=value
            with self.assertRaises(ValueError): self.parse(rows)

    def test_no_retry_authority_from_failed_or_malformed_output(self):
        for rc,stdout,stderr in ((1,raw(fixture()),b''),(0,b'{}',b''),
                                (0,b'x'*1048577,b''),(0,raw(fixture()),b'unknown warning'),
                                (0,b'[{"type":"message","type":"reasoning"}]',b'')):
            with self.assertRaises(ValueError): p.parse(rc,stdout,stderr,PROMPT,SESSION)
        rows=fixture();rows[2]['content'][0]['text']='{"a":1,"a":2}'
        with self.assertRaises(ValueError): self.parse(rows)
        rows=fixture();rows[2]['content'][0]['text']='{"a":NaN}'
        with self.assertRaises(ValueError): self.parse(rows)

    def test_invalid_request_identifiers(self):
        for prompt,session in (('',SESSION),('bad\0prompt',SESSION),(PROMPT,'not-uuid')):
            with self.assertRaises(ValueError): p.argv(prompt,session)
