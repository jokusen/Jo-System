"""Pure fixtures: no process launch, live data or receipt generation."""
from dataclasses import replace
import unittest
import project_prelaunch_contract as p

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.intent=p.Intent(7,"1"*32,"alpha",2,"2"*64,
            "01234567-0123-4567-89ab-0123456789ab",
            "jotasks-project-"+"3"*32+".service",p.SOURCE_DIGEST,p.SHA256,
            "4"*64,1030,5030)
        self.process=p.Process("5"*32,42,1234,17,99,(10,11,12,13))
        self.observed=p.Observation(self.intent,self.process,"exact_held_bootstrap",
            999,4999,True,True,True,True,True,True)
        self.current=replace(self.observed,checked_at=1000,checked_boot=5000)
    def result(self,reason,**kw):
        args=dict(intent=self.intent,measured=self.observed,current=self.current,
            now=1000,boot_now=5000,boot=self.intent.boot,consumed=False,revoked=False)
        args.update(kw);r=p.review(**args)
        self.assertEqual(r["result"],reason)
        self.assertIs(r["authorizes_execution"],False)
        self.assertIs(r["receipt_created"],False)
    def test_exact_match_is_not_authority(self):
        self.result("MATCH_REVIEW_ONLY")
    def test_prior_inert_diagnostic_cannot_qualify(self):
        self.result("NOT_EXACT_HELD_QUALIFICATION",measured=replace(self.observed,mode="held_inert_probe"))
    def test_running_observation_cannot_qualify(self):
        self.result("NOT_EXACT_HELD_QUALIFICATION",measured=replace(self.observed,mode="observation_only",held=False))
    def test_every_gate_must_be_boolean_true(self):
        for field in ("held","exact_bootstrap","independent_isolation","resource_clear","health_clear","custody_clear"):
            for value in (False,None,1):
                with self.subTest(field=field,value=value):
                    self.result("NOT_EXACT_HELD_QUALIFICATION",current=replace(self.current,**{field:value}))
    def test_binding_changes(self):
        for field,value in (("job",8),("request","a"*32),("project","beta"),("generation",3),
            ("policy","a"*64),("boot","11111111-1111-1111-1111-111111111111"),
            ("unit","jotasks-project-"+"a"*32+".service"),("source","a"*64),
            ("launcher","a"*64),("argv","a"*64),("expires_at",1029),("expires_boot",5029)):
            with self.subTest(field=field):
                self.result("INTENT_OR_PROCESS_UNBOUND",current=replace(self.current,intent=replace(self.intent,**{field:value})))
    def test_process_identity_changes(self):
        for field,value in (("invocation","a"*32),("pid",43),("start_ticks",1235),
                ("cgroup_device",18),("cgroup_inode",100),("namespaces",(10,11,12,14))):
            self.result("PROCESS_IDENTITY_CHANGED",current=replace(self.current,process=replace(self.process,**{field:value})))
    def test_bad_process_identity(self):
        for field,value in (("pid",True),("namespaces",[10,11,12,13]),("invocation","x")):
            self.result("INTENT_OR_PROCESS_UNBOUND",current=replace(self.current,process=replace(self.process,**{field:value})))
    def test_expiry_wall(self):
        self.result("INTENT_EXPIRED_OR_CLOCK_CHANGED",now=1030,boot_now=5030)
    def test_expiry_boottime(self):
        self.result("INTENT_EXPIRED_OR_CLOCK_CHANGED",boot_now=5030)
    def test_clock_discontinuity(self):
        self.result("INTENT_EXPIRED_OR_CLOCK_CHANGED",boot_now=5003)
    def test_old_or_future_observation(self):
        for a,b in ((970,4970),(1001,5001),(999,4990)):
            self.result("OBSERVATION_STALE_OR_CLOCK_CHANGED",measured=replace(self.observed,checked_at=a,checked_boot=b))
    def test_backward_observation(self):
        self.result("OBSERVATION_ORDER",current=replace(self.current,checked_at=998,checked_boot=4998))
    def test_consumed(self):
        self.result("RETIRED_OR_REVOKED",consumed=True)
    def test_revoked(self):
        self.result("RETIRED_OR_REVOKED",revoked=True)
    def test_unknown_or_wrong_boot(self):
        self.result("INVALID_OR_UNKNOWN",consumed=None)
        self.result("INVALID_OR_UNKNOWN",boot="11111111-1111-1111-1111-111111111111")
    def test_bool_generation_rejected(self):
        self.result("INVALID_OR_UNKNOWN",intent=replace(self.intent,generation=True))

if __name__=="__main__":unittest.main()
