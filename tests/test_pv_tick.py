# SPDX-License-Identifier: EUPL-1.2
from datetime import datetime, timedelta, timezone
import unittest
from JoEnergy.pv_tick import capture_once, CaptureDenied

T = datetime(2026, 12, 10, 11, 40, tzinfo=timezone.utc)

def run(result='AC_SINGLE_PROBE_COMPLETE', value=0):
    return {'result':result, 'production_written':False,
        'gatt_cleanup':'CLIENT_DISCONNECTED' if value is not None else 'not_created',
        'proxy_cleanup':'DISCONNECTED_AND_SCANNER_GONE','manager_cleanup':'MANAGER_STOPPED',
        'samples':[] if value is None else [{'observed_at_utc':T.isoformat(),'ac_power_w':value}],
        'first_read_observation':{'classification':'VALID_REPLY'}}

class Tick(unittest.IsolatedAsyncioTestCase):
    async def drive(self, result, checks=(True,True)):
        self.calls=0
        self.rows=[]
        checks=iter(checks)
        async def sample():
            self.calls+=1
            return result
        async def check(): return next(checks)
        await capture_once(sample,check,self.rows.append,clock=lambda:T+timedelta(seconds=5))
    async def test_real_zero_keeps_timestamp(self):
        await self.drive(run())
        self.assertEqual(self.calls,1)
        self.assertEqual(self.rows,[{'schema':'joenergy.pv-ac/v1','read_only':True,'online':True,
            'observed_at_utc':T.isoformat(),'ac_power_w':0,'sample_period_seconds':900}])
    async def test_absence_is_a_gap(self):
        await self.drive(run('TARGET_NOT_VISIBLE',None))
        self.assertFalse(self.rows[0]['online'])
        self.assertIsNone(self.rows[0]['ac_power_w'])
    async def test_matching_unusable_reply_is_a_gap(self):
        row=run('INVALID_AC_SAMPLE',None)
        row.update(gatt_cleanup='CLIENT_DISCONNECTED', first_read_observation={'classification':'UNUSABLE_REPLY_STOP'})
        await self.drive(row)
        self.assertIsNone(self.rows[0]['ac_power_w'])
    async def test_bad_cleanup_refuses_any_write(self):
        row=run()
        row['proxy_cleanup']='UNVERIFIED'
        with self.assertRaises(CaptureDenied):
            await self.drive(row)
        self.assertEqual(self.rows,[])
    async def test_host_change_discards_valid_read(self):
        with self.assertRaises(CaptureDenied):
            await self.drive(run(),(True,False))
        self.assertEqual(self.rows,[])
    async def test_gate_before_radio(self):
        with self.assertRaises(CaptureDenied):
            await self.drive(run(),(False,))
        self.assertEqual(self.calls,0)
    async def test_unknown_reply_never_becomes_gap(self):
        with self.assertRaises(CaptureDenied):
            await self.drive(run('STOP_REPLY_MISMATCH',None))
        self.assertEqual(self.rows,[])
    async def test_non_numeric_and_stale_fail(self):
        for value in (True,float('nan'),-1,1201):
            with self.subTest(value=value), self.assertRaises(CaptureDenied):
                await self.drive(run(value=value))
        row=run()
        row['samples'][0]['observed_at_utc']=(T-timedelta(hours=1)).isoformat()
        with self.assertRaises(CaptureDenied):
            await self.drive(row)

    async def test_malformed_nested_records_deny_instead_of_crash(self):
        for bad in (None,[],run()|{"samples":[[]]},run()|{"first_read_observation":"invalid"}):
            with self.subTest(bad=bad),self.assertRaises(CaptureDenied):
                await self.drive(bad)
            self.assertEqual(self.rows,[])

    async def test_existing_public_log_distinguishes_zero_and_gap(self):
        import json
        from JoEnergy.pv_log import summarize
        from JoEnergy.pv_ac import pv_value
        await self.drive(run())
        measured=self.rows[0]
        await self.drive(run("TARGET_NOT_VISIBLE",None))
        gap=self.rows[0]
        self.assertEqual(pv_value(measured),0)
        self.assertIsNone(pv_value(gap))
        report=summarize([json.dumps(measured),json.dumps(gap)])
        self.assertEqual((report["valid"],report["zero_w"],report["missing"]),(1,1,1))

    async def test_new_recovery_gap_requires_complete_evidence(self):
        base=run("PV_TRANSIENT_LINK_LOST",None)|{"gatt_cleanup":"CLIENT_DISCONNECTED","proxy_slots_verified":True,"failure_stage":"nonce","first_read_observation":None}
        await self.drive(base)
        self.assertIsNone(self.rows[0]["ac_power_w"])
        self.assertFalse(self.rows[0]["online"])
        for bad in ({"proxy_slots_verified":False},{"proxy_slots_verified":1},{"failure_stage":"login"},{"failure_stage":"read"},{"first_read_observation":{"classification":"UNUSABLE_REPLY_STOP"}},{"gatt_cleanup":"not_created"},{"proxy_cleanup":"CLEANUP_UNVERIFIED"}):
            with self.subTest(bad=bad), self.assertRaises(CaptureDenied):
                await self.drive(base|bad)
            self.assertEqual(self.rows,[])
        await self.drive(base|{"failure_stage":"read","first_read_observation":{"classification":"LINK_DOWN_BEFORE_REQUEST"}})
        self.assertIsNone(self.rows[0]["ac_power_w"])
