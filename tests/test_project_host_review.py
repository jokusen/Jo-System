# SPDX-License-Identifier: EUPL-1.2
"""Pure fixtures: never create a live attestation or activate work."""
from dataclasses import replace
import unittest
from JoTasks import project_host_review as r
from JoTasks import host_resource_reader as obs

BOOT="01234567-0123-4567-89ab-0123456789ab"
NOW=1000000

class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.clearance=r.RescueClearance(BOOT,NOW-100,NOW+3600,True,True)
        self.review=r.Review(BOOT,NOW,7200,True,True,
            tuple(r.Health(role,NOW-60,True) for role in sorted(r.SMART_ROLES)),
            True,0,True,obs.observation(ram=8192,free=40000,memory=0,io=0,
                                        swap=100,archive="archive_work_pending"))
    def test_clear_fixture_never_authorizes(self):
        v=r.assess(self.review,self.clearance,NOW,BOOT)
        self.assertEqual(v["reasons"],[])
        self.assertIs(v["authorizes_execution"],False)
    def test_missing_clearance_not_replaced_by_passive_checks(self):
        self.assertEqual(r.assess(self.review,None,NOW,BOOT)["reasons"],
                         ["INDEPENDENT_RESCUE_CLEARANCE_MISSING"])
    def test_clearance_expiry_wrong_boot_or_missing_interlock(self):
        for kw in (dict(expires=NOW),dict(starts=NOW+1),dict(boot="other"),
                   dict(restart_interlock_verified=False),dict(raw_rescue_inactive=False),
                   dict(expires=NOW+8*86400),dict(raw_rescue_inactive=1)):
            self.assertIn("INDEPENDENT_RESCUE_CLEARANCE_MISSING",
                r.assess(self.review,replace(self.clearance,**kw),NOW,BOOT)["reasons"])
    def test_invalid_or_stale_review(self):
        for kw in (dict(checked_at=NOW-61),dict(checked_at=NOW+1),dict(boot="other")):
            self.assertEqual(r.assess(replace(self.review,**kw),self.clearance,NOW,BOOT)["reasons"],
                             ["REVIEW_INVALID_OR_STALE"])
    def test_health_checks(self):
        for kw,reason in (
            (dict(uptime_seconds=3599),"UPTIME_INSUFFICIENT"),
            (dict(smart_monitor_active=False),"SMART_MONITOR_UNVERIFIED"),
            (dict(smart_allowlist_verified=False),"SMART_MONITOR_UNVERIFIED"),
            (dict(kernel_window_complete=False),"KERNEL_EVIDENCE_UNCLEAR"),
            (dict(kernel_error_count=1),"KERNEL_EVIDENCE_UNCLEAR"),
            (dict(raw_recovery_process_absent=False),"RAW_RECOVERY_PROCESS_PRESENT_OR_UNKNOWN")):
            self.assertIn(reason,r.assess(replace(self.review,**kw),self.clearance,NOW,BOOT)["reasons"])
    def test_smart_roles_and_freshness(self):
        a,b,c=self.review.smart
        for records in ((a,a,c),(a,b),(replace(a,recorded=NOW-3701),b,c),
                        (replace(a,recorded=NOW+1),b,c),(replace(a,unremarkable=False),b,c)):
            self.assertIn("SMART_EVIDENCE_INCOMPLETE",
                r.assess(replace(self.review,smart=records),self.clearance,NOW,BOOT)["reasons"])
    def test_resource_wait(self):
        for change in (dict(free=100),dict(io=6),dict(archive="archive_running"),
                       dict(archive="unknown"),dict(memory=None)):
            args=dict(ram=8192,free=40000,memory=0,io=0,swap=100,archive="archive_work_pending")
            args.update(change)
            v=replace(self.review,resources=obs.observation(**args))
            self.assertIn("RESOURCE_WAIT",r.assess(v,self.clearance,NOW,BOOT)["reasons"])
    def test_malformed_resource_evidence(self):
        v=replace(self.review,resources={"advice":"execute"})
        self.assertIn("RESOURCES_INVALID",r.assess(v,self.clearance,NOW,BOOT)["reasons"])
