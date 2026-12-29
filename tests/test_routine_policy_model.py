# SPDX-License-Identifier: EUPL-1.2
"""Pure classification without a queue, worker, provider or local grant."""
from dataclasses import replace
import unittest
from JoTasks import routine_policy as r

class RoutineModelTests(unittest.TestCase):
    def setUp(self):
        self.routine=r.Routine("synthetic",r.Action.TEST,1,"a"*64)
        self.state=r.OwnerState(self.routine,True,True,True,True,True)

    def test_exact_facts_only_eligible(self):
        self.assertIs(r.decide(self.routine,self.state),r.Decision.ELIGIBLE)
        for key in ("grant_active","audit_available","eligible_job","zero_cost","hardware_action_none"):
            with self.subTest(key=key):
                self.assertIs(r.decide(self.routine,replace(self.state,**{key:False})),r.Decision.BLOCKED)
        self.assertIs(r.decide(self.routine,replace(self.state,observed=replace(self.routine,generation=2))),r.Decision.BLOCKED)

    def test_malformed_type_never_eligible(self):
        for value in (None,{},replace(self.routine,project=True),replace(self.routine,binding_sha256=None),replace(self.routine,generation=True)):
            self.assertIs(r.decide(value,self.state),r.Decision.BLOCKED)
        self.assertIs(r.decide(self.routine,None),r.Decision.BLOCKED)

    def test_privileged_paths_not_created_by_model(self):
        for action in (r.Action.INSTALL,r.Action.RECOVERY):
            routine=replace(self.routine,action=action)
            state=replace(self.state,observed=routine)
            self.assertIs(r.decide(routine,state),r.Decision.OPERATOR_REQUIRED)
            self.assertIs(r.decide(routine,replace(state,operator_authorized=routine)),r.Decision.ELIGIBLE)
        excluded=replace(self.routine,action=r.Action.P004_LIVE_CI)
        self.assertIs(r.decide(excluded,replace(self.state,observed=excluded)),r.Decision.OUTSIDE_ROUTINE_POLICY)
