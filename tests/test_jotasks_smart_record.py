"""Passive cache/clock fixture tests. No real device queries or root writes."""
import datetime
import unittest
from JoTasks import smart_record as p
from zoneinfo import ZoneInfo
TZ=ZoneInfo('UTC')

STAMP="2026-12-16 12:00:00"
NOW=int(datetime.datetime.fromisoformat(STAMP).replace(tzinfo=TZ).timestamp())+10
NVME=(STAMP+";critical-warning;0;media-errors;0;available-spare;100;available-spare-threshold;10;\n").encode()
ATA=(STAMP+";5;100;0;197;100;0;198;100;0;199;100;0;\n").encode()
class HealthTests(unittest.TestCase):
    def test_two_supported_formats(self):
        for role,raw in (("nvme",NVME),("ata",ATA)):
            self.assertEqual(p.parse_health(role,raw,NOW,timezone=TZ),p.Health(role,NOW-10,True))
    def test_warning_and_missing_indicators(self):
        for raw in (NVME.replace(b"media-errors;0",b"media-errors;1"),
                    NVME.replace(b"available-spare;100",b"available-spare;5"),
                    NVME.replace(b"available-spare-threshold;10;",b""),
                    NVME.replace(b"critical-warning;0;",b"")):
            self.assertFalse(p.parse_health("nvme",raw,NOW,timezone=TZ).unremarkable)
    def test_invalid_stale_duplicate_or_partial(self):
        for raw,clock in ((NVME,NOW+3701),(NVME,NOW-11),(NVME[:-1],NOW),
                          (NVME.replace(b"media-errors",b"critical-warning"),NOW),
                          (NVME.replace(b";0;available-spare",b";available-spare"),NOW)):
            with self.assertRaises(ValueError):p.parse_health("nvme",raw,clock,timezone=TZ)
        with self.assertRaises(ValueError):p.parse_health("unknown",NVME,NOW,timezone=TZ)
    def test_incomplete_tuple_rejected_before_indicator_evaluation(self):
        for role,raw in (
            ("ata",ATA.replace(b";100;",b";;")),
            ("ata",ATA.replace(b"199;100;0;",b"199;100;0;;")),
            ("nvme",NVME.replace(b"media-errors;0;",b"media-errors;;")),
        ):
            with self.subTest(role=role,raw=raw):
                with self.assertRaises(ValueError):
                    p.parse_health(role,raw,NOW,timezone=TZ)
    def test_multiple_lines_and_ambiguous_clocks_rejected(self):
        for raw in (NVME+NVME, NVME.replace(b"media-errors",b"media-errors\n")):
            with self.assertRaises(ValueError):
                p.parse_health("nvme",raw,NOW,timezone=TZ)
        tz=ZoneInfo("Europe/Berlin")
        for stamp in ("2026-10-25 02:30:00","2026-03-29 02:30:00"):
            now=int(datetime.datetime.fromisoformat(stamp).replace(tzinfo=tz).timestamp())+10
            with self.assertRaises(ValueError):
                p.parse_health("nvme",NVME.replace(STAMP.encode(),stamp.encode()),now,timezone=tz)

    def test_cli_checks_copy_without_device_access(self):
        import json
        import subprocess
        import tempfile
        import sys
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'record.csv'
            path.write_bytes(NVME)
            args=[sys.executable,'-B','-m','JoTasks.smart_record',str(path),
                  '--format','nvme','--timezone','UTC','--as-of',str(NOW)]
            r=subprocess.run(args,capture_output=True,text=True,check=True)
            report=json.loads(r.stdout)
            self.assertTrue(report['unremarkable'])
            self.assertTrue(report['historical_evaluation'])
            self.assertEqual(report['evaluated_at'],NOW)
            self.assertEqual(path.read_bytes(),NVME)
            path.write_bytes(NVME[:-1])
            r=subprocess.run(args,capture_output=True,text=True)
            self.assertEqual(r.returncode,2)
            self.assertIsNone(json.loads(r.stdout)['unremarkable'])
