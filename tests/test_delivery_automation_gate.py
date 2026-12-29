"""Read-only offline protocol tests; intentionally no GitHub/host/mock device calls."""
from __future__ import annotations
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from JoLight.delivery.automation_gate import assess, dedup_key, load_policy, InvalidEvidence

NOW = 1792480000
OLD = 'b' * 40
NEW = 'a' * 40


def evidence():
    return {
        'repository': 'example-org/example-project',
        'branch': 'feature/example-review',
        'expected_parent_sha': OLD,
        'remote_head_sha': OLD,
        'scope': 'example-scope',
        'finding_ids': ['P2-example-1'],
        'event_id': 'github:example-pr:review:example-1',
        'observed_at': NOW - 15,
        'source': 'synthetic-test',
        'local_implementation_reported': True,
        'artifact_bytes_available': False,
        'artifact_validated': False,
        'delivered_head_sha': None,
        'delivery_parent_sha': None,
        'ci_head_sha': OLD,
        'ci_python_311': 'success',
        'ci_python_313': 'success',
        'review_head_sha': OLD,
        'current_p1_p2': 1,
        'substeps': [{'name':'read-only', 'exit_code':0}],
        'active_writers': 1,
        'event_already_handled': False,
        'host_required': False,
        'host_verified': False,
        'hardware_action': 'NONE',
        'production_deployment': 'NONE',
    }


class OfflineGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = load_policy(Path(__file__).resolve().parents[1] / 'JoLight/delivery/state-machine.json')

    def check(self, x, state):
        result = assess(x, self.policy, now=NOW)
        self.assertEqual(result['state'], state, result)
        self.assertEqual(result['permissions'], {'merge':False,'deploy':False,'hardware':False,'dispatch':False})

    def delivered(self):
        x=evidence();x.update(artifact_bytes_available=True,artifact_validated=True,
            delivered_head_sha=NEW,delivery_parent_sha=OLD,remote_head_sha=NEW,
            ci_head_sha=NEW,review_head_sha=NEW,current_p1_p2=0)
        return x

    def test_local_commit_unavailable_artifact(self):
        self.check(evidence(), 'ARTIFACT_UNAVAILABLE')
    def test_local_only_commit_is_not_delivery(self):
        x=evidence();x.update(artifact_bytes_available=True,artifact_validated=True)
        self.check(x,'DELIVERY_BLOCKED')
    def test_reported_commit_not_visible_on_remote(self):
        x=self.delivered();x['remote_head_sha']=OLD
        self.check(x,'DELIVERY_BLOCKED')
    def test_incomplete_artifact_invalid(self):
        x=evidence();x['artifact_bytes_available']=True
        self.check(x,'DELIVERY_BLOCKED')
    def test_remote_head_parent_moved(self):
        x=self.delivered();x['delivery_parent_sha']='c'*40
        self.check(x,'STALE_PARENT')
    def test_old_successful_ci_is_not_current_ci(self):
        x=self.delivered();x['ci_head_sha']=OLD
        self.check(x,'WAITING_FOR_EXACT_HEAD_CI')
    def test_python_313_failure(self):
        x=self.delivered();x['ci_python_313']='failure'
        self.check(x,'CI_FAILED')
    def test_ci_cancelled_blocks(self):
        x=self.delivered();x['ci_python_311']='cancelled'
        self.check(x,'WAITING_FOR_EXACT_HEAD_CI')
    def test_missing_current_review(self):
        x=self.delivered();x['review_head_sha']=OLD
        self.check(x,'WAITING_FOR_FINAL_REVIEW')
    def test_open_p2_blocks(self):
        x=self.delivered();x['current_p1_p2']=1
        self.check(x,'REVIEW_BLOCKED')
    def test_only_advisory_ready_even_when_all_green(self):
        self.check(self.delivered(),'READY_FOR_MANUAL_MERGE_REVIEW')
    def test_partial_substep_exit128_preempts_green(self):
        x=self.delivered();x['substeps'].append({'name':'git status','exit_code':128})
        self.check(x,'PARTIAL_JOB_FAILURE')
    def test_two_writers_block(self):
        x=self.delivered();x['active_writers']=2
        self.check(x,'ORCHESTRATOR_CONFLICT')
    def test_duplicate_event_block(self):
        x=evidence();x['event_already_handled']=True
        self.check(x,'DUPLICATE_EVENT')
    def test_host_required_without_verified_host(self):
        x=self.delivered();x['host_required']=True
        self.check(x,'HOST_STATUS_UNKNOWN')
    def test_hardware_request_is_never_authorized(self):
        x=self.delivered();x['hardware_action']='POWER_ON'
        self.check(x,'HARDWARE_BLOCKED')
    def test_deploy_request_is_never_authorized(self):
        x=self.delivered();x['production_deployment']='DEPLOY'
        self.check(x,'DEPLOYMENT_BLOCKED')
    def test_future_or_stale_evidence_is_rejected(self):
        for delta in (1, -400):
            x=self.delivered();x['observed_at']=NOW+delta
            self.check(x,'EVIDENCE_STALE')
    def test_duplicate_key_is_order_invariant(self):
        x=evidence();y=copy.deepcopy(x);y['finding_ids'].reverse();y['event_id']='different-event'
        self.assertEqual(dedup_key(x),dedup_key(y))
    def test_different_scope_changes_key(self):
        x=evidence();y=copy.deepcopy(x);y['scope']='different'
        self.assertNotEqual(dedup_key(x),dedup_key(y))
    def test_missing_keys_invalid(self):
        x=evidence();del x['ci_python_313']
        with self.assertRaises(InvalidEvidence):assess(x,self.policy,now=NOW)
    def test_wrong_sha_invalid(self):
        x=evidence();x['remote_head_sha']='beef'
        with self.assertRaises(InvalidEvidence):assess(x,self.policy,now=NOW)
    def test_untrusted_manual_claim_is_advisory_only(self):
        x=self.delivered();x['source']='operator-claim'
        self.check(x,'EVIDENCE_UNVERIFIED')
    def test_synthetic_complete_is_always_advisory(self):
        x=self.delivered()
        self.check(x,'READY_FOR_MANUAL_MERGE_REVIEW')
    def test_illegal_state_policy_rejected(self):
        bad=copy.deepcopy(self.policy);bad['states'].append('AUTO_HARDWARE_ON')
        with self.assertRaises(InvalidEvidence):assess(evidence(),bad,now=NOW)
    def test_failed_job_substep_must_be_real_int(self):
        x=evidence();x['substeps']=[{'name':'git status','exit_code':True}]
        with self.assertRaises(InvalidEvidence):assess(x,self.policy,now=NOW)

if __name__=='__main__': unittest.main()
