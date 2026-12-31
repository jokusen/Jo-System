"""No live grants, hardware probes or scheduled dispatch."""
from dataclasses import replace
import unittest
from unittest.mock import patch,Mock
import os
import pathlib
import socket
import project_regression as regression
import project_scoped_review as scoped
import project_host_review as host
import host_observation as obs

BOOT="01234567-0123-4567-89ab-0123456789ab"
POLICY="a"*64
NOW=1000000

class ScopedTests(unittest.TestCase):
    def setUp(self):
        self.review=host.Review(BOOT,NOW,7200,True,True,
            tuple(host.Health(role,NOW-60,True) for role in sorted(host.SMART_ROLES)),
            True,0,False,obs.observation(ram=8192,free=40000,memory=0,io=0,
                                        swap=100,archive="archive_work_pending"))
        self.isolation=scoped.Isolation(BOOT,NOW,POLICY,regression.SOURCE_DIGEST,
            scoped.PROFILE,True,True,True,True,True,True,True,True,True)
    def assess(self,r=None,i=None):
        return scoped.assess(r or self.review,self.isolation if i is None else i,POLICY,NOW,BOOT)
    def test_isolated_scope_with_rescue_never_authorizes(self):
        v=self.assess()
        self.assertEqual(v["reasons"],[])
        self.assertIs(v["rescue_inactivity_required"],False)
        self.assertIs(v["authorizes_execution"],False)
        self.assertIn("INDEPENDENT_RESCUE_CLEARANCE_MISSING",host.assess(self.review,None,NOW,BOOT)["reasons"])
    def test_missing_or_untrusted_isolation(self):
        for i in (False,replace(self.isolation,independent_verified=False),
                  replace(self.isolation,private_devices=1),replace(self.isolation,source="b"*64),
                  replace(self.isolation,policy="b"*64),replace(self.isolation,profile="other"),
                  replace(self.isolation,boot="other"),replace(self.isolation,checked_at=NOW-61),
                  replace(self.isolation,checked_at=NOW+1)):
            v=self.assess(i=i)
            self.assertIn("ISOLATION_UNVERIFIED",v["reasons"])
            self.assertIn("INDEPENDENT_RESCUE_CLEARANCE_MISSING",v["reasons"])
            self.assertIs(v["authorizes_execution"],False)
    def test_every_containment_fact_required(self):
        for key in ("exact_workload","private_devices","no_effective_privileges","no_network",
                    "source_readonly","outside_data_denied","scratch_only","resource_limits_verified"):
            self.assertIn("ISOLATION_UNVERIFIED",self.assess(i=replace(self.isolation,**{key:False}))["reasons"])
    def test_existing_health_and_resource_waits_preserved(self):
        for changes in (dict(kernel_window_complete=False),dict(kernel_error_count=1),
                        dict(smart_monitor_active=False),dict(smart=()),dict(uptime_seconds=1)):
            self.assertTrue(self.assess(r=replace(self.review,**changes))["reasons"])
        for changes in (dict(free=100),dict(io=6),dict(archive="archive_running"),
                        dict(archive="unknown"),dict(memory=None)):
            kw=dict(ram=8192,free=40000,memory=0,io=0,swap=0,archive="archive_work_pending")
            kw.update(changes)
            self.assertIn("RESOURCE_WAIT",self.assess(r=replace(self.review,resources=obs.observation(**kw)))["reasons"])
    def test_wrong_scope_and_stale_review(self):
        self.assertEqual(scoped.assess(self.review,self.isolation,"bad",NOW,BOOT)["reasons"],["INVALID_SCOPE"])
        self.assertEqual(self.assess(r=replace(self.review,checked_at=NOW-61))["reasons"],["REVIEW_INVALID_OR_STALE"])

class ContainmentTests(unittest.TestCase):
    def run_check(self,*,uid=1000,devices=(),kmsg=False,privileges="0",nnp="1",readonly=True,network=False):
        with patch.object(regression.os,"geteuid",return_value=uid), \
             patch.object(pathlib.Path,"rglob",return_value=devices), \
             patch.object(regression.os.path,"lexists",return_value=kmsg), \
             patch.object(pathlib.Path,"read_text",return_value=f"NoNewPrivs: {nnp}\\nCapEff: {privileges}\\n".replace("\\n","\n")), \
             patch.object(regression.os,"statvfs",return_value=Mock(f_flag=os.ST_RDONLY if readonly else 0)), \
             patch.object(socket,"socket",side_effect=None if network else OSError):
            regression.verify_containment()
    def test_positive_fixture(self):
        self.run_check()
    def test_denial_fixtures(self):
        import stat
        device=Mock();device.lstat.return_value=Mock(st_mode=stat.S_IFBLK)
        for kw in (dict(uid=0),dict(devices=[device]),dict(kmsg=True),dict(privileges="1"),
                   dict(nnp="0"),dict(readonly=False),dict(network=True)):
            with self.subTest(kw=kw),self.assertRaises(ValueError):self.run_check(**kw)
    def test_cpu_limit_bound(self):
        self.assertIn("-pCPUQuota=20%",regression.LIMITS)
        self.assertEqual(regression.EXECUTOR.count("verify_containment()"),3)
