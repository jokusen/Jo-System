# SPDX-License-Identifier: EUPL-1.2
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from JoEnergy.pv_runner import run_tick, StartDenied
from JoEnergy.pv_slot import SlotDenied

@unittest.skipUnless(os.name=="posix","POSIX admission fixture")
class Runner(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.wall=4000
        self.health=True
        self.allowed=True
        self.rows=[]
        self.t=0
    async def tick(self):
        async def consent(): return self.allowed
        async def host(): return self.health
        async def read():
            self.t+=1
            return {'result':'TARGET_NOT_VISIBLE','production_written':False,'samples':[],
              'gatt_cleanup':'not_created','proxy_cleanup':'DISCONNECTED_AND_SCANNER_GONE',
              'manager_cleanup':'MANAGER_STOPPED'}
        return await run_tick(self.root,boot='boot',authorize=consent,healthy=host,read=read,
                sink=self.rows.append,wall=lambda:self.wall,mono=lambda:self.wall,
                clock=lambda:datetime(2026,12,10,12,tzinfo=timezone.utc))
    async def test_unapproved_never_opens_slot_or_radio(self):
        self.allowed=False
        with self.assertRaises(StartDenied): await self.tick()
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(self.t,0)
    async def test_unhealthy_never_opens_slot_or_radio(self):
        self.health=False
        with self.assertRaises(StartDenied): await self.tick()
        self.assertEqual(list(self.root.iterdir()),[])
        self.assertEqual(self.t,0)
    async def test_restart_cannot_take_second_sample_inside_spacing(self):
        await self.tick()
        self.wall+=10
        with self.assertRaisesRegex(SlotDenied,'COOLDOWN'): await self.tick()
        self.assertEqual(self.t,1)
        self.assertEqual(len(self.rows),1)
    async def test_revoke_after_read_leaves_no_dashboard_record(self):
        async def consent(): return self.t==0
        async def host(): return True
        async def read(): self.t+=1; return {}
        from JoEnergy.pv_tick import CaptureDenied
        with self.assertRaisesRegex(CaptureDenied,'POSTCHECK'):
            await run_tick(self.root,boot='boot',authorize=consent,healthy=host,read=read,
                sink=self.rows.append,wall=lambda:4000,mono=lambda:4000)
        self.assertEqual(self.t,1)
        self.assertEqual(self.rows,[])
