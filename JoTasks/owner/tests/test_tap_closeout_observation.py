import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import tap_closeout_observation as c
import tap_observation as t

class CloseoutTests(unittest.TestCase):
    def setUp(self):
        self.binding=dict(boot="a"*32,invocation="b"*32,serial_sha="c"*64)
        self.now=900_000_000
        self.checks=dict.fromkeys(c.CHECKS,"PASS")
        self.raw=c.encode_result(self.binding,self.now-2_000_000,self.checks)

    def test_exact_result_sanitized(self):
        v=c.parse(self.raw,self.binding,self.now)
        self.assertEqual(v["state"],"PASS")
        self.assertEqual(v["age_seconds"],2)
        self.assertEqual(v["checks"],self.checks)
        self.assertFalse(v["authorizes_execution"])
        for value in self.binding.values():self.assertNotIn(value,json.dumps(v))

    def test_partial_and_failure(self):
        for state in ("UNKNOWN","FAIL"):
            checks=self.checks|{"original_firewall":state}
            raw=c.encode_result(self.binding,self.now,checks)
            self.assertEqual(c.parse(raw,self.binding,self.now)["state"],state)

    def test_other_attempt_boot_serial_rejected(self):
        for k in self.binding:
            with self.assertRaises(ValueError):
                c.parse(self.raw,self.binding|{k:"d"*len(self.binding[k])},self.now)
        with self.assertRaises(ValueError):c.parse(self.raw,None,self.now)

    def test_future_and_stale(self):
        with self.assertRaises(ValueError):c.parse(self.raw,self.binding,self.now-3_000_000)
        self.assertEqual(c.parse(self.raw,self.binding,self.now+c.MAX_AGE*1000000),c.unknown("STALE"))

    def test_no_extra_fields_or_authority(self):
        d=json.loads(self.raw)
        for changes in ({"authorizes_execution":True},{"secret":"no"},{"checked_boot_us":True},
                        {"checks":self.checks|{"raw_rules":"PASS"}},
                        {"checks":self.checks|{"original_firewall":True}}):
            with self.assertRaises(ValueError):
                c.parse(json.dumps(d|changes).encode(),self.binding,self.now)
        with self.assertRaises(ValueError):
            c.parse(self.raw.replace(b'"schema":',b'"schema":"wrong","schema":',1),self.binding,self.now)

    def test_display_rejects_mixed_result_and_privilege(self):
        v=c.parse(self.raw,self.binding,self.now)
        for changes in ({"state":"FAIL"},{"authorizes_execution":True},{"age_seconds":300},
                        {"checks":self.checks|{"resources_absent":"UNKNOWN"}}):
            with self.assertRaises(ValueError):c.validate_display(v|changes)

    def test_file_custody_and_replacement(self):
        with tempfile.TemporaryDirectory() as root:
            directory=Path(root)/c.DIRECTORY
            directory.mkdir(mode=0o700)
            f=directory/c.FILENAME
            f.write_bytes(self.raw);f.chmod(0o444)
            self.assertEqual(c._read_from(root,os.getuid(),self.binding,self.now)["state"],"PASS")
            f.chmod(0o666)
            with self.assertRaises(ValueError):c._read_from(root,os.getuid(),self.binding,self.now)
            f.chmod(0o444)
            link=directory/"link"
            os.link(f,link)
            with self.assertRaises(ValueError):c._read_from(root,os.getuid(),self.binding,self.now)
            link.unlink();f.rename(link);f.symlink_to(link)
            with self.assertRaises(OSError):c._read_from(root,os.getuid(),self.binding,self.now)
            f.unlink();link.rename(f)
            directory.chmod(0o777)
            with self.assertRaises(ValueError):c._read_from(root,os.getuid(),self.binding,self.now)
            directory.chmod(0o700)
            with self.assertRaises(ValueError):c._read_from(root,os.getuid()+1,self.binding,self.now)

    def test_no_binding_no_read(self):
        with patch.object(c,"_read_from") as reader:
            self.assertEqual(c.read(None),c.unknown())
            reader.assert_not_called()

    def test_missing_live_report(self):
        with patch.object(c,"_read_from",side_effect=FileNotFoundError):
            self.assertEqual(c.read(self.binding),c.unknown())

    def test_historical_binding_separated_from_display(self):
        from test_tap_observation import TapObservationTests
        f=TapObservationTests();f.setUp()
        v,b=t._from_rows(f.rows,f.boot,2000400)
        self.assertEqual(v["state"],"HISTORICAL_GUEST_PASS")
        self.assertEqual(b,self.binding)
        self.assertNotIn("serial_sha",v)
        v,b=t._from_rows(f.rows[:-1],f.boot,2000400)
        self.assertIsNone(b)
        self.assertEqual(v["state"],"UNVERIFIED")

    def test_ui_displays_report_without_grant_and_hides_without_guest(self):
        from test_development_readonly_page import SAMPLE,PLANNER,PROVIDERS
        import jocontrol_view
        v=c.parse(self.raw,self.binding,self.now)
        tap=dict(t.unknown("HISTORICAL_GUEST_PASS"),age_seconds=2)
        p=PLANNER|{"tap_observation":tap,"tap_closeout_observation":v}
        html=jocontrol_view.render(SAMPLE,p,PROVIDERS).decode()
        self.assertIn("Prüfresultate gemeldet",html)
        self.assertIn("Firewall-Abgleich",html)
        self.assertIn("Keine aktuelle Netzwerk- oder Ausführungsfreigabe",html)
        for wrong in (p|{"tap_observation":t.unknown()},
                      p|{"tap_closeout_observation":v|{"authorizes_execution":True}}):
            html=jocontrol_view.render(SAMPLE,wrong,PROVIDERS).decode()
            self.assertNotIn("Prüfresultate gemeldet",html)

    def test_planner_uses_one_bound_journal_read(self):
        import jocontrol_planner as p
        import subprocess
        from test_moved_jocontrol_planner import PlannerAdapterTests
        payload=PlannerAdapterTests.payload()
        tap=dict(t.unknown("HISTORICAL_GUEST_PASS"),age_seconds=2)
        with patch.object(p.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(payload).encode())),patch.object(p.kernel_observation,"read",return_value=p.kernel_observation.unknown()),patch.object(t,"read_with_binding",return_value=(tap,self.binding)) as guest,patch.object(c,"read_pair",return_value=(c.unknown(),c.no_history())) as close:
            result=p.planner_snapshot()
        guest.assert_called_once_with();close.assert_called_once_with(self.binding)
        self.assertNotIn(self.binding["serial_sha"],json.dumps(result))


    def test_expired_result_preserves_only_separate_history(self):
        current,history=c.parse_pair(self.raw,self.binding,self.now+301_000_000)
        self.assertEqual(current,c.unknown("STALE"))
        self.assertEqual(history["state"],"HISTORICAL_PASS")
        self.assertFalse(history["authorizes_execution"])
        self.assertEqual(history["checks"],self.checks)
        with self.assertRaises(ValueError):c.validate_display(history)
        with self.assertRaises(ValueError):c.validate_history(history|{"authorizes_execution":True})

    def test_history_binding_and_missing(self):
        with self.assertRaises(ValueError):
            c.parse_pair(self.raw,self.binding|{"boot":"e"*32},self.now)
        self.assertEqual(c.read_pair(None),(c.unknown(),c.no_history()))
        with patch.object(c,"_read_from",side_effect=FileNotFoundError):
            self.assertEqual(c.read_pair(self.binding),(c.unknown(),c.no_history()))

    def test_history_failure_not_success(self):
        raw=c.encode_result(self.binding,self.now-302_000_000,self.checks|{"original_firewall":"FAIL"})
        current,history=c.parse_pair(raw,self.binding,self.now)
        self.assertEqual(current["state"],"STALE")
        self.assertEqual(history["state"],"HISTORICAL_FAIL")

    def test_history_ui_separate_from_current(self):
        from test_development_readonly_page import SAMPLE,PLANNER,PROVIDERS
        import jocontrol_view
        current,history=c.parse_pair(self.raw,self.binding,self.now+301_000_000)
        tap=dict(t.unknown("HISTORICAL_GUEST_PASS"),age_seconds=900)
        p=PLANNER|{"tap_observation":tap,"tap_closeout_observation":current,"tap_closeout_history":history}
        page=jocontrol_view.render(SAMPLE,p,PROVIDERS).decode()
        self.assertIn("Bericht veraltet",page)
        self.assertIn("Letzter Abschlussbericht: bestanden",page)
        self.assertIn("keine aktuelle Zustandsbestätigung",page)
        for bad in (p|{"tap_observation":t.unknown()},p|{"tap_closeout_history":history|{"authorizes_execution":True}}):
            self.assertNotIn("Letzter Abschlussbericht: bestanden",jocontrol_view.render(SAMPLE,bad,PROVIDERS).decode())
