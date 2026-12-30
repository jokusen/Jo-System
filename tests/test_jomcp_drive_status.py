# SPDX-License-Identifier: EUPL-1.2
"""Synthetic in-memory transport, never a real Drive connection."""
from pathlib import Path
import sys
import json
import hashlib
import unittest
from JoMCP import status_snapshot as e
from JoMCP import drive_status as s

FID="FixtureFileId01"

def sample(t,**kw):
    return json.dumps(dict(schema=e.SCHEMA,mode="read_only_snapshot",observed_at=t,
        jotasks=dict.fromkeys(e.TASK_STATES,0),jodata=dict.fromkeys(e.DATA_STATES,0),
        active_or_pending_grants=0,services=dict.fromkeys(e.SERVICES,"active"),
        free_mib=100)|kw).encode()

class Fake:
    def __init__(self,raw):
        self.raw=raw
        self.writes=0
        self.permission=[dict(type="user",role="owner",emailAddress="fixture@example.invalid")]
    def list(self):
        return [dict(ID=FID,Path="status.json",IsDir=False,MimeType="application/json",
            Size=len(self.raw),Hashes={"sha256":hashlib.sha256(self.raw).hexdigest()},
            Metadata={"owner":"fixture@example.invalid","permissions":json.dumps(self.permission)})]
    def read(self):return self.raw
    def write(self,raw):self.writes+=1;self.raw=raw

class DriveTests(unittest.TestCase):
    def test_due_update(self):
        t=Fake(sample(100))
        self.assertEqual(s.publish(t,FID,lambda:sample(400),lambda:400),"UPDATED")
        self.assertEqual(t.raw,sample(400))
        self.assertEqual(t.writes,1)
    def test_not_due_never_collects(self):
        t=Fake(sample(100))
        self.assertEqual(s.publish(t,FID,lambda:self.fail("collect"),lambda:399),"NOT_DUE")
        self.assertEqual(t.writes,0)
    def test_stale_display(self):
        with self.assertRaisesRegex(ValueError,"STALE"):s.validate(sample(100),700)
        self.assertEqual(s.validate(sample(100),699)["observed_at"],100)
    def test_future_and_extra_field(self):
        for raw in (sample(401),sample(400,secret="canary")):
            with self.assertRaises(ValueError):s.validate(raw,400)
    def test_extra_permission(self):
        t=Fake(sample(100));t.permission.append(dict(type="anyone",role="reader"))
        with self.assertRaisesRegex(ValueError,"NOT_PRIVATE"):s.publish(t,FID,lambda:sample(400),lambda:400)
        self.assertEqual(t.writes,0)
    def test_wrong_id(self):
        t=Fake(sample(100))
        with self.assertRaisesRegex(ValueError,"REMOTE_IDENTITY"):s.publish(t,"AnotherFixtureId",lambda:sample(400),lambda:400)
    def test_corrupt_old(self):
        t=Fake(b"{}")
        with self.assertRaises(ValueError):s.publish(t,FID,lambda:sample(400),lambda:400)
        self.assertEqual(t.writes,0)
    def test_stale_candidate(self):
        t=Fake(sample(100))
        with self.assertRaisesRegex(ValueError,"STALE"):s.publish(t,FID,lambda:sample(370),lambda:400)
        self.assertEqual(t.writes,0)
    def test_remote_changed_during_collection(self):
        t=Fake(sample(100))
        def collect():t.raw=sample(399);return sample(400)
        with self.assertRaisesRegex(ValueError,"REMOTE_CHANGED"):s.publish(t,FID,collect,lambda:400)
        self.assertEqual(t.writes,0)
    def test_uncertain_write_not_replayed(self):
        t=Fake(sample(100))
        def uncertain(raw):t.writes+=1;raise TimeoutError()
        t.write=uncertain
        with self.assertRaises(TimeoutError):s.publish(t,FID,lambda:sample(400),lambda:400)
        self.assertEqual(t.writes,1)
    def test_readback_mismatch(self):
        t=Fake(sample(100))
        def wrong(raw):t.writes+=1;t.raw=sample(399)
        t.write=wrong
        with self.assertRaisesRegex(ValueError,"WRITE_UNCERTAIN"):s.publish(t,FID,lambda:sample(400),lambda:400)
        self.assertEqual(t.writes,1)

    def test_receipt_window_remote_permission_change_does_not_write(self):
        t=Fake(sample(100))
        def receipt(old,new):
            t.permission.append(dict(type="anyone",role="reader"))
        with self.assertRaisesRegex(ValueError,"NOT_PRIVATE"):
            s.publish(t,FID,lambda:sample(400),lambda:400,before_write=receipt)
        self.assertEqual(t.writes,0)

    def test_clock_rollback_between_checks_does_not_write(self):
        t=Fake(sample(100))
        ticks=iter([400,400,401,400,400,400])
        with self.assertRaisesRegex(ValueError,"CLOCK_ROLLBACK"):
            s.publish(t,FID,lambda:sample(400),lambda:next(ticks))
        self.assertEqual(t.writes,0)
