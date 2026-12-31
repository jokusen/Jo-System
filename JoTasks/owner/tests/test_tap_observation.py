import copy
import unittest
from unittest.mock import patch
import tap_observation as t

class TapObservationTests(unittest.TestCase):
    def setUp(self):
        self.boot="a"*32
        self.inv="b"*32
        def manager(msg,stamp):
            return dict(_UID="0",_PID="1",_SYSTEMD_UNIT="init.scope",UNIT=t.UNIT,
                        MESSAGE_ID=msg,INVOCATION_ID=self.inv,_BOOT_ID=self.boot,
                        __MONOTONIC_TIMESTAMP=str(stamp))
        self.rows=[manager(t.START,100),dict(_UID="996",_PID="12",_SYSTEMD_UNIT=t.UNIT,
            _SYSTEMD_INVOCATION_ID=self.inv,_BOOT_ID=self.boot,__MONOTONIC_TIMESTAMP="200",
            MESSAGE="VM_TAP_ACCEPTANCE_PASS NO_AUTH NO_MODEL SERIAL_SHA256="+"c"*64),
            manager(t.STOP,300),manager(t.FINISH,400)]

    def read(self,rows):
        return t.from_rows(rows,self.boot,2000400)

    def test_historical_only(self):
        r=self.read(self.rows)
        self.assertEqual(r["state"],"HISTORICAL_GUEST_PASS")
        self.assertEqual(r["age_seconds"],2)
        self.assertFalse(r["authorizes_execution"])
        self.assertEqual(r["protected_closeout"],"UNVERIFIED")

    def test_missing_and_duplicate_and_out_of_order(self):
        for rows in (self.rows[:-1],self.rows[1:],self.rows[:2]+self.rows[1:],
                     [self.rows[0],self.rows[2],self.rows[1],self.rows[3]]):
            self.assertEqual(self.read(rows)["state"],"UNVERIFIED")

    def test_spoofed_identity_and_wrong_invocation(self):
        for i,k,v in ((0,"_UID","1000"),(1,"_UID","1000"),(1,"_SYSTEMD_INVOCATION_ID","d"*32),
                      (2,"_PID","10"),(3,"INVOCATION_ID","d"*32),(1,"_BOOT_ID","d"*32)):
            rows=copy.deepcopy(self.rows);rows[i][k]=v
            self.assertEqual(self.read(rows)["state"],"UNVERIFIED")

    def test_newer_attempt_not_hidden(self):
        new=dict(self.rows[0],INVOCATION_ID="d"*32,__MONOTONIC_TIMESTAMP="500")
        self.assertEqual(self.read(self.rows+[new])["state"],"UNVERIFIED")

    def test_no_protected_claim(self):
        r=self.read(self.rows)
        for changed in (dict(r,protected_closeout="PASS"),dict(r,authorizes_execution=True)):
            with self.assertRaises(ValueError):t.validate(changed)

    def test_unavailable_journal(self):
        with patch.object(t.journal,"command",side_effect=OSError):
            self.assertEqual(t.read(),t.unknown())


    def test_manager_failure_cannot_be_ignored(self):
        new=dict(self.rows[-1],MESSAGE_ID="f"*32,__MONOTONIC_TIMESTAMP="500")
        self.assertEqual(self.read(self.rows+[new])["state"],"UNVERIFIED")

    def test_view_display_and_fail_closed(self):
        from test_development_readonly_page import SAMPLE,PLANNER,PROVIDERS
        import jocontrol_view
        obs=self.read(self.rows)
        page=jocontrol_view.render(SAMPLE,PLANNER|{"tap_observation":obs},PROVIDERS).decode()
        self.assertIn("Historischer VM-Gasttest erfolgreich",page)
        self.assertIn("Geschützter Abschlussabgleich",page)
        forged=dict(obs,protected_closeout="PASS",authorizes_execution=True)
        page=jocontrol_view.render(SAMPLE,PLANNER|{"tap_observation":forged},PROVIDERS).decode()
        self.assertNotIn("Historischer VM-Gasttest erfolgreich",page)
        self.assertIn("Journalnachweis nicht verfügbar",page)
