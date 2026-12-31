"""Offline/no-network subprocess contract tests; never invoke real Codex."""
from pathlib import Path
import stat
import tempfile
import threading
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import codex_provider as cp

EVENTS = [
    {'type': 'thread.started', 'thread_id': 'private-ignore'},
    {'type': 'turn.started'},
    {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'CODEX_OK'}},
    {'type': 'turn.completed', 'usage': {'input_tokens': 15777, 'cached_input_tokens': 8064,
                                       'output_tokens': 7}},
]


class CodexProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='jotasks-codex-tests-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cli = self.root / 'codex-test-shim'

    def shim(self, events=EVENTS, *, exitcode=0, sleep=0.0, stderr='', extra_bytes=0):
        # The stub validates a fixed read-only CLI, rather than invoking Codex.
        code = '''#!/usr/bin/env python3
import json, sys, time
assert sys.argv[1:4] == ['exec', '--ephemeral', '--ignore-user-config']
assert '--sandbox' in sys.argv and sys.argv[sys.argv.index('--sandbox')+1]=='read-only'
assert 'forced_login_method="chatgpt"' in sys.argv
assert 'model_provider="openai"' in sys.argv
assert 'features.shell_tool=false' in sys.argv
assert 'notify=[]' in sys.argv and 'mcp_servers={}' in sys.argv
assert not any(k in __import__('os').environ for k in ('OPENAI_API_KEY','CODEX_API_KEY','LD_PRELOAD'))
assert sys.argv[-1] == 'Keine Tools verwenden oder Dateien lesen. Antworte ausschließlich mit CODEX_OK.'
for event in EVENTS:
 print(json.dumps(event), flush=True)
if STDERR: print(STDERR, file=sys.stderr, flush=True)
if EXTRABYTES: print('x'*EXTRABYTES, flush=True)
time.sleep(SLEEP)
sys.exit(EXITCODE)
'''
        import json
        script = code.replace('EVENTS', repr(events)).replace('STDERR',repr(stderr)).replace(
            'EXTRABYTES',repr(extra_bytes)).replace('SLEEP',repr(sleep)).replace('EXITCODE',repr(exitcode))
        # Replacements target tokens only in this simple generated fixture.
        self.cli.write_text(script, encoding='utf-8')
        self.cli.chmod(0o700)
        return self.cli

    def run_probe(self, **kwargs):
        return cp.run_readonly_probe(cli_path=self.cli, scratch_root=self.root, **kwargs)

    def test_real_subprocess_jsonl_receipt_and_usage(self):
        self.shim(stderr='DO_NOT_ECHO_PRIVATE_DATA')
        receipt = self.run_probe()
        self.assertEqual(receipt.status, 'SUCCEEDED')
        self.assertEqual(receipt.reason, 'VERIFIED_READONLY')
        self.assertEqual((receipt.input_tokens, receipt.cached_input_tokens,
                          receipt.output_tokens), (15777, 8064, 7))
        self.assertNotIn('PRIVATE', str(receipt))
        self.assertEqual(receipt.child_exit_class, 'ZERO')
        self.assertEqual(receipt.jsonl_events, 4)
        self.assertGreater(receipt.stdout_bytes, 0)
        self.assertGreater(receipt.stderr_bytes, 0)
        self.assertEqual(list(self.root.glob('codex-probe-*')), [])

    def test_missing_binary_and_world_writable_binary_blocked(self):
        self.assertEqual(self.run_probe().reason, 'UNTRUSTED_OR_MISSING_CLI')
        self.shim()
        self.cli.chmod(0o777)
        self.assertEqual(self.run_probe().reason, 'UNTRUSTED_OR_MISSING_CLI')

    def test_unsafe_directory_blocked(self):
        self.shim()
        self.root.chmod(0o777)
        self.assertEqual(self.run_probe().reason, 'UNTRUSTED_SCRATCH_ROOT')
        self.root.chmod(0o700)

    def test_cancel_before_start(self):
        self.shim()
        flag = threading.Event(); flag.set()
        self.assertEqual(self.run_probe(cancel=flag).status, 'CANCELLED')

    def test_missing_completion_is_not_success(self):
        self.shim(EVENTS[:-1])
        receipt = self.run_probe()
        self.assertEqual(receipt.reason, 'INCOMPLETE_RECEIPT')
        self.assertEqual(receipt.child_exit_class, 'ZERO')
        self.assertEqual(receipt.jsonl_events, 3)
        self.assertGreater(receipt.stdout_bytes, 0)

    def test_zero_exit_with_completely_empty_streams_never_succeeds(self):
        self.shim(events=[])
        receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason),('BLOCKED','INCOMPLETE_RECEIPT'))
        self.assertEqual((receipt.input_tokens,receipt.output_tokens),(0,0))
        self.assertEqual(receipt.child_exit_class, 'ZERO')
        self.assertEqual((receipt.stdout_bytes,receipt.stderr_bytes,receipt.jsonl_events),
                         (0,0,0))

    def test_sanitized_failed_receipt_counts_stderr_but_never_discloses_it(self):
        from dataclasses import asdict
        import json
        self.shim(events=[], stderr='SECRET_DIAGNOSTIC_NEVER_EXPOSE')
        receipt = self.run_probe()
        self.assertEqual((receipt.status, receipt.reason), ('BLOCKED','INCOMPLETE_RECEIPT'))
        self.assertEqual(receipt.child_exit_class,'ZERO')
        self.assertEqual(receipt.stdout_bytes,0)
        self.assertGreater(receipt.stderr_bytes,0)
        self.assertEqual(receipt.jsonl_events,0)
        self.assertNotIn('SECRET_DIAGNOSTIC_NEVER_EXPOSE', json.dumps(asdict(receipt)))
        self.assertNotIn('SECRET_DIAGNOSTIC_NEVER_EXPOSE', repr(receipt))

    def test_detached_tty_sensitive_cli_emits_verified_jsonl(self):
        self.shim()
        script=self.cli.read_text().replace('import json, sys, time',
            'import json, sys, time, os\n'
            'try:\n'
            ' fd=os.open("/dev/tty",os.O_RDWR|os.O_NOCTTY)\n'
            ' os.close(fd)\n'
            'except OSError: sys.exit(0)\n'
            'if not (sys.stdin.isatty() and sys.stdout.isatty()): sys.exit(0)\n'
            'assert os.tcgetpgrp(0)==os.getpgrp()\n'
            'assert os.getsid(0)==os.getpgrp()')
        self.cli.write_text(script)
        self.assertEqual(self.run_probe().status,'SUCCEEDED')

    def test_crlf_jsonl_is_accepted_but_embedded_carriage_return_is_not(self):
        self.shim()
        script=self.cli.read_text().replace('print(json.dumps(event), flush=True)',
                                           'sys.stdout.write(json.dumps(event)+"\\r\\n"); sys.stdout.flush()')
        self.cli.write_text(script)
        self.assertEqual(self.run_probe().status,'SUCCEEDED')
        self.cli.write_text(script.replace('json.dumps(event)+','json.dumps(event).replace("{", "{\\r", 1)+'))
        self.assertEqual(self.run_probe().reason,'INVALID_TERMINAL_LINE')

    def test_pty_failure_has_no_pipe_or_shell_fallback(self):
        from unittest.mock import patch
        self.shim()
        with patch.object(cp.pty,'openpty',side_effect=OSError('private-error')), \
             patch.object(cp.subprocess,'Popen') as spawn:
            receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason),('BLOCKED','PTY_SPAWN_FAILED'))
        self.assertNotIn('private-error',str(receipt))
        spawn.assert_not_called()

    def test_spawn_failure_closes_both_terminal_descriptors(self):
        import os
        from unittest.mock import patch
        self.shim()
        before=len(os.listdir('/proc/self/fd'))
        with patch.object(cp.subprocess,'Popen',side_effect=OSError('not-for-output')):
            self.assertEqual(self.run_probe().reason,'PTY_SPAWN_FAILED')
        self.assertEqual(len(os.listdir('/proc/self/fd')),before)

    def test_stderr_jsonl_cannot_impersonate_stdout(self):
        import json
        self.shim(events=[],stderr='\n'.join(json.dumps(event) for event in EVENTS))
        self.assertEqual(self.run_probe().reason,'INCOMPLETE_RECEIPT')

    def test_terminal_eof_with_unterminated_json_is_not_completion(self):
        import json
        wire='\r\n'.join(json.dumps(event) for event in EVENTS)+'\r'
        self.cli.write_text('#!/usr/bin/env python3\nimport sys\n'
                            'sys.stdout.buffer.write('+repr(wire.encode())+')\n'
                            'sys.stdout.buffer.flush()\n')
        self.cli.chmod(0o700)
        self.assertEqual(self.run_probe().reason,'INCOMPLETE_JSONL')

    def test_wrong_reply_fails(self):
        bad = [*EVENTS]
        bad[2] = {'type':'item.completed','item':{'type':'agent_message','text':'WRONG'}}
        self.shim(bad)
        self.assertEqual(self.run_probe().reason, 'UNEXPECTED_REPLY')

    def test_explicit_error_event_fails(self):
        self.shim([{'type':'turn.failed'}])
        self.assertEqual(self.run_probe().reason, 'CODEX_FAILED')

    def test_bad_usage_fails(self):
        bad = [*EVENTS]
        bad[3] = {'type':'turn.completed','usage':{'input_tokens':1,'cached_input_tokens':2,'output_tokens':1}}
        self.shim(bad)
        self.assertEqual(self.run_probe().reason, 'INVALID_USAGE')

    def test_nonzero_exit_is_not_success(self):
        self.shim(exitcode=17)
        self.assertEqual(self.run_probe().reason, 'NONZERO_EXIT')

    def test_child_timeout_and_cleanup(self):
        self.shim(events=[],sleep=3)
        self.assertEqual(self.run_probe(timeout_seconds=1).status, 'TIMED_OUT')
        self.assertEqual(list(self.root.glob('codex-probe-*')), [])

    def test_output_is_bounded(self):
        self.shim(extra_bytes=cp.MAX_STREAM_BYTES + 100)
        receipt = self.run_probe()
        self.assertEqual(receipt.status, 'BLOCKED')
        self.assertIn(receipt.reason, ('OUTPUT_LIMIT','EVENT_TOO_LARGE'))

    def test_invalid_timeout_rejected(self):
        self.shim()
        for value in (-1, True, 121):
            with self.subTest(value=value):
                self.assertEqual(self.run_probe(timeout_seconds=value).reason, 'INVALID_TIMEOUT')

    def test_duplicate_completion_rejected(self):
        self.shim([*EVENTS, EVENTS[-1]])
        self.assertEqual(self.run_probe().reason, 'DUPLICATE_COMPLETION')


    def test_cancel_running_child(self):
        import time
        self.shim(events=[], sleep=4)
        flag = threading.Event()
        receipts = []
        def runner():
            receipts.append(self.run_probe(timeout_seconds=10, cancel=flag))
        thread = threading.Thread(target=runner)
        thread.start()
        time.sleep(0.35)
        flag.set()
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(receipts[0].status, 'CANCELLED')
        self.assertEqual(list(self.root.glob('codex-probe-*')), [])

    def test_out_of_order_events_blocked(self):
        self.shim(EVENTS[1:])
        self.assertEqual(self.run_probe().reason, 'INVALID_SEQUENCE')

    def test_jsonl_not_accepted_without_complete_line(self):
        self.shim([*EVENTS, {'type': 'unknown'}])
        self.assertEqual(self.run_probe().reason, 'EVENT_AFTER_COMPLETION')

    def test_tool_execution_event_is_not_a_probe(self):
        from dataclasses import asdict
        import json
        self.shim([*EVENTS[:2], {'type':'item.completed',
                  'item':{'type':'command_execution','command':'DO_NOT_ECHO_SECRET'}}, *EVENTS[2:]],
                  stderr='DONT_ECHO_STDERR')
        receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason),
                         ('BLOCKED','TOOL_EVENT_FORBIDDEN'))
        self.assertEqual(receipt.forbidden_item_class,'COMMAND_EXECUTION')
        self.assertEqual(receipt.launch_kind,'OTHER_ENTRYPOINT')
        self.assertEqual(receipt.child_exit_class,'GUARD_STOP')
        self.assertEqual(receipt.jsonl_events,3)
        self.assertGreater(receipt.stdout_bytes,0)
        self.assertNotIn('DO_NOT_ECHO_SECRET',json.dumps(asdict(receipt)))
        self.assertNotIn('DONT_ECHO_STDERR',json.dumps(asdict(receipt)))

    def test_unrecognized_item_category_does_not_leak_raw_type_or_payload(self):
        from dataclasses import asdict
        import json
        self.shim([*EVENTS[:2],{'type':'item.started',
                  'item':{'type':'SECRET_UNRECOGNIZED_TYPE',
                          'text':'SECRET_NEVER_ECHO'}}])
        receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason,receipt.forbidden_item_class),
                         ('BLOCKED','TOOL_EVENT_FORBIDDEN','OTHER_ITEM'))
        self.assertEqual(receipt.launch_kind,'OTHER_ENTRYPOINT')
        self.assertEqual(receipt.jsonl_events,3)
        self.assertNotIn('SECRET_',json.dumps(asdict(receipt)))

    def test_official_pinned_nonmessage_item_classes_all_fail_closed(self):
        # Matches rust-v0.160.1 exec_events.rs; status/error/plan items
        # must not be mislabeled as command execution or accepted silently.
        for kind, category in (
                ('command_execution','COMMAND_EXECUTION'),
                ('file_change','FILE_CHANGE'),('mcp_tool_call','MCP_TOOL'),
                ('collab_tool_call','COLLAB_TOOL'),('web_search','WEB_SEARCH'),
                ('todo_list','TODO_LIST'),('error','ERROR_ITEM')):
            with self.subTest(kind=kind):
                self.shim([*EVENTS[:2],{'type':'item.started',
                          'item':{'type':kind,'id':'PRIVATE_ID',
                                  'message':'SECRET_EVENT_BODY'}}])
                receipt=self.run_probe()
                expected_reason=('CODEX_ERROR_ITEM' if kind=='error'
                                 else 'TOOL_EVENT_FORBIDDEN')
                self.assertEqual((receipt.status,receipt.reason,receipt.forbidden_item_class),
                                 ('BLOCKED',expected_reason,category))
                self.assertEqual(receipt.jsonl_events,3)
                self.assertNotIn('SECRET_EVENT_BODY',repr(receipt))

    def test_missing_item_type_is_malformed_not_assumed_tool(self):
        self.shim([*EVENTS[:2],{'type':'item.completed',
                  'item':{'id':'PRIVATE_ID','message':'SECRET_EVENT_BODY'}}])
        receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason,receipt.forbidden_item_class),
                         ('BLOCKED','TOOL_EVENT_FORBIDDEN','MALFORMED_ITEM'))
        self.assertEqual(receipt.jsonl_events,3)
        self.assertNotIn('SECRET_EVENT_BODY',repr(receipt))

    def test_official_error_item_before_turn_stays_blocked(self):
        # A runtime/bootstrap error can occur before turn.started;
        # do not confuse it with a successful tool-free model answer.
        self.shim([EVENTS[0],{'type':'item.completed',
                  'item':{'type':'error','message':'SECRET_BOOTSTRAP_ERROR'}}])
        receipt=self.run_probe()
        self.assertEqual((receipt.status,receipt.reason,receipt.forbidden_item_class),
                         ('BLOCKED','CODEX_ERROR_ITEM','ERROR_ITEM'))
        self.assertEqual(receipt.jsonl_events,2)
        self.assertNotIn('SECRET_BOOTSTRAP_ERROR',repr(receipt))


    def test_second_message_after_completion_is_rejected(self):
        self.shim([*EVENTS, EVENTS[2]])
        self.assertEqual(self.run_probe().reason, 'EVENT_AFTER_COMPLETION')

    def test_api_key_environment_is_not_inherited(self):
        import os
        from unittest.mock import patch
        self.shim()
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fake-test-only',
                                     'CODEX_API_KEY':'fake-test-only'}):
            self.assertEqual(self.run_probe().status,'SUCCEEDED')

    def test_project_config_blocks_before_spawn(self):
        self.shim()
        (self.root/'.codex').mkdir()
        (self.root/'.codex/config.toml').write_text('notify=["not-allowed"]')
        self.assertEqual(self.run_probe().reason,'PROJECT_CONFIG_NOT_ADMITTED')

    def test_subprocess_has_hard_cpu_memory_and_file_limits(self):
        self.shim()
        script=self.cli.read_text().replace('import json, sys, time',
            'import json, sys, time, resource\n'
            'assert resource.getrlimit(resource.RLIMIT_AS)[1] == 2147483648\n'
            'assert resource.getrlimit(resource.RLIMIT_CPU)[1] == 60\n'
            'assert resource.getrlimit(resource.RLIMIT_FSIZE)[1] == 1048576')
        self.cli.write_text(script)
        self.assertEqual(self.run_probe().status,'SUCCEEDED')

    def test_timeout_kills_descendant_ignoring_term(self):
        import os
        import sys
        import time
        pidfile=self.root/'descendant.pid'
        child='import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(20)'
        self.cli.write_text('#!/usr/bin/env python3\nimport subprocess,time,pathlib\n'
            'p=subprocess.Popen('+repr([sys.executable,'-c',child])+')\n'
            'pathlib.Path('+repr(str(pidfile))+').write_text(str(p.pid))\ntime.sleep(20)\n')
        self.cli.chmod(0o700)
        self.assertEqual(self.run_probe(timeout_seconds=1).status,'TIMED_OUT')
        pid=int(pidfile.read_text())
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            try:
                # A reaped process is absent; a pending init reaping is already dead.
                state=Path('/proc')/str(pid)/'stat'
                # procfs can return ESRCH if the task disappears during read.
                # A missing task or zombie is the intended cleanup result.
                if state.read_text().split()[2]=='Z': break
            except (FileNotFoundError,ProcessLookupError): break
            time.sleep(.02)
        else:
            os.kill(pid,9)
            self.fail('descendant survived bounded cleanup')


if __name__ == '__main__':
    unittest.main()
