# SPDX-License-Identifier: EUPL-1.2
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from JoEnergy.pv_tick import CaptureDenied
from JoEnergy.pv_slot import SlotDenied

try:
    from JoEnergy import pv_journal
except ImportError:
    pv_journal = None

NOW=datetime(2026,1,1,23,59,tzinfo=timezone.utc)

@unittest.skipUnless(os.name=='posix','private POSIX state')
class Journal(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name); self.t=NOW; self.seconds=1000;self.events=[]
    async def yes(self):return True
    def row(self,w):
        return dict(schema='joenergy.pv-ac/v1',read_only=True,online=w is not None,observed_at_utc=self.t.isoformat(),ac_power_w=w,sample_period_seconds=900)
    def report(self,w):
        return dict(result='AC_SINGLE_PROBE_COMPLETE' if w is not None else 'TARGET_NOT_VISIBLE',production_written=False,samples=[dict(ac_power_w=w,observed_at_utc=self.t.isoformat())] if w is not None else [],gatt_cleanup='CLIENT_DISCONNECTED' if w is not None else 'not_created',proxy_cleanup='DISCONNECTED_AND_SCANNER_GONE',manager_cleanup='MANAGER_STOPPED',first_read_observation={'classification':'VALID_REPLY'} if w is not None else None)
    async def run_capture(self,w=0,*,read=None,authorized=None,healthy=None):
        self.assertIsNotNone(pv_journal,'public service journal absent')
        async def sample(): self.events.append('read');return self.report(w)
        return await pv_journal.run_journal_tick(self.root,boot='boot',authorize=authorized or self.yes,healthy=healthy or self.yes,read=read or sample,wall=lambda:self.seconds,mono=lambda:self.seconds,clock=lambda:self.t)
    async def test_gap_and_zero_in_existing_log_and_utc_rollover(self):
        from JoEnergy.pv_log import summarize
        self.assertIsNone((await self.run_capture(None))['ac_power_w'])
        self.t+=timedelta(minutes=16);self.seconds+=960
        self.assertEqual((await self.run_capture(0))['ac_power_w'],0)
        files=sorted(self.root.glob('*.jsonl'));self.assertEqual([p.name for p in files],['2026-01-01.jsonl','2026-01-02.jsonl'])
        r=summarize([p.read_text() for p in files]);self.assertEqual((r['valid'],r['zero_w'],r['missing']),(1,1,1))
        self.assertFalse((self.root/'cleanup.pending').exists());self.assertEqual(files[0].stat().st_mode&0o777,0o600)
    async def test_failed_or_unverified_read_holds_until_operator(self):
        async def broken():self.events.append('read');return {'result':'unverified'}
        with self.assertRaises(CaptureDenied):await self.run_capture(read=broken)
        self.assertTrue((self.root/'cleanup.pending').is_file());self.assertEqual(list(self.root.glob('*.jsonl')),[])
        self.seconds+=1000
        with self.assertRaises(pv_journal.JournalDenied):await self.run_capture()
        self.assertEqual(self.events,['read'])
    async def test_cooldown_does_not_create_hold(self):
        await self.run_capture()
        with self.assertRaises(SlotDenied):await self.run_capture()
        self.assertEqual(self.events,['read']);self.assertFalse((self.root/'cleanup.pending').exists())
    async def test_precheck_denied_creates_no_files(self):
        async def no():return False
        from JoEnergy.pv_runner import StartDenied
        with self.assertRaises(StartDenied):await self.run_capture(authorized=no)
        self.assertEqual(list(self.root.iterdir()),[])
    async def test_symlink_never_followed_and_hold_retained(self):
        target=self.root/'target';target.write_text('leave me')
        (self.root/'2026-01-01.jsonl').symlink_to(target)
        with self.assertRaises((OSError,pv_journal.JournalDenied)):await self.run_capture()
        self.assertEqual(target.read_text(),'leave me');self.assertTrue((self.root/'cleanup.pending').is_file())
    async def test_partial_existing_record_denies_append(self):
        target=self.root/'2026-01-01.jsonl';target.write_text('{');target.chmod(0o600)
        with self.assertRaises(pv_journal.JournalDenied):await self.run_capture()
        self.assertEqual(target.read_text(),'{');self.assertTrue((self.root/'cleanup.pending').is_file())
    async def test_record_schema_rejects_extras(self):
        self.assertIsNotNone(pv_journal)
        with self.assertRaises(pv_journal.JournalDenied):pv_journal.publish(self.root,self.row(0)|{'private':'not a measurement'})
        self.assertEqual(list(self.root.iterdir()),[])
    async def test_publication_rejects_duplicate_or_backward_timestamp(self):
        self.assertIsNotNone(pv_journal);pv_journal.publish(self.root,self.row(0));p=self.root/'2026-01-01.jsonl';before=p.read_bytes()
        with self.assertRaises(pv_journal.JournalDenied):pv_journal.publish(self.root,self.row(1))
        self.assertEqual(p.read_bytes(),before)
    async def test_hardlinked_journal_rejected(self):
        self.assertIsNotNone(pv_journal);p=self.root/'target';p.write_text('');p.chmod(0o600);os.link(p,self.root/'2026-01-01.jsonl')
        with self.assertRaises(pv_journal.JournalDenied):pv_journal.publish(self.root,self.row(0))
        self.assertEqual(p.read_bytes(),b'')
    async def test_cancelled_read_does_not_clear_hold(self):
        self.assertIsNotNone(pv_journal);entered=asyncio.Event()
        async def read():entered.set();await asyncio.Event().wait()
        task=asyncio.create_task(self.run_capture(read=read));await asyncio.wait_for(entered.wait(),1);task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        self.assertTrue((self.root/'cleanup.pending').is_file());self.assertEqual(list(self.root.glob('*.jsonl')),[])

    async def test_verified_transient_gap_restarts_only_at_next_slot(self):
        async def lost():
            self.events.append('read')
            return self.report(None)|dict(result='PV_TRANSIENT_LINK_LOST',
                gatt_cleanup='CLIENT_DISCONNECTED',proxy_slots_verified=True,
                failure_stage='nonce')
        self.assertIsNone((await self.run_capture(read=lost))['ac_power_w'])
        self.assertFalse((self.root/'cleanup.pending').exists())
        with self.assertRaises(SlotDenied):
            await self.run_capture()
        self.assertEqual(self.events,['read'])
        self.seconds+=960
        self.t+=timedelta(seconds=960)
        self.assertEqual((await self.run_capture(0))['ac_power_w'],0)
        self.assertEqual(self.events,['read','read'])

    async def test_unverified_slot_recovery_retains_hold(self):
        async def lost():
            return self.report(None)|dict(result='PV_TRANSIENT_LINK_LOST',
                gatt_cleanup='CLIENT_DISCONNECTED',proxy_slots_verified=False,
                failure_stage='nonce')
        with self.assertRaises(CaptureDenied):
            await self.run_capture(read=lost)
        self.assertTrue((self.root/'cleanup.pending').is_file())
        self.seconds+=960
        with self.assertRaises(pv_journal.JournalDenied):
            await self.run_capture()
        self.assertEqual(self.events,[])
