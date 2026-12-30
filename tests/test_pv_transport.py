# SPDX-License-Identifier: EUPL-1.2
import unittest
import asyncio
from unittest.mock import patch
from types import SimpleNamespace
from JoEnergy.pv_transport import acquire, audit_proxy_slots

class TestTransport(unittest.IsolatedAsyncioTestCase):
    async def drive(self,*,allow=True,seen=True,address='02:00:00:00:00:01',clean=True,backend=True,nonce_cleanup=True,allow_checks=None,target='02:00:00:00:00:01',rmi='RMI-000000000001',read_wait=None,close_wait=None,close_entered=None,read_entered=None,connect_fail=False, fail_stage=None, fail_type=ConnectionError, disconnected=True, slots=None, classification="VALID_REPLY", observation=True,proof=True):
        self.events=[]
        ev=self.events
        class Manager:
            async def async_setup(self):ev.append('setup')
            def async_stop(self):ev.append('stop_manager')
            def async_scanner_by_source(self,source):
                return None if 'stop_proxy' in ev else 'scanner'
            def async_ble_device_from_address(self,*args,**kwargs):
                ev.append('find')
                return SimpleNamespace(address=address,details={'source':'source'}) if seen else None
        class Proxy:
            _cli=None
            async def start(self):ev.append('proxy')
            async def stop(self):ev.append('stop_proxy')
        class Client:
            is_connected=True
            @property
            def enc_rand(self):return 42
            @enc_rand.setter
            def enc_rand(self,value):
                if not nonce_cleanup:raise RuntimeError('fixture cleanup')

            _client=SimpleNamespace(is_connected=True)
            def fail(self, stage):
                if fail_stage==stage:
                    if disconnected:
                        self.is_connected=False
                        self._client.is_connected=False
                    raise fail_type("synthetic private detail")
            async def connect(self):
                ev.append('connect')
                self.fail("connect")
                if connect_fail:raise RuntimeError('fixture link')
            async def disconnect(self):
                ev.append('disconnect')
                self._client.is_connected=False
            async def async_extract_enc_rand(self):
                ev.append('nonce'); self.fail('nonce')
        class Session:
            first_read={} if observation else None
            def __init__(self,client,**kw):
                self.client=client
                ev.append(('session',kw['read_limit'],kw['request_time_fields']))
            async def login(self):
                ev.append('login');self.client.fail('login');return 'LOGIN_CONFIRMED'
            async def read_once(self):
                ev.append('read')
                self.client.fail('read')
                if read_entered:read_entered.set()
                if read_wait:await read_wait.wait()
                return 'AC_SAMPLE_NOT_PERSISTED',{'ac_power_w':0,'observed_at_utc':'2026-12-10T12:00:00+00:00'}
            async def close(self):
                ev.append('close')
                if close_entered:close_entered.set()
                if close_wait:await close_wait.wait()
                return 'CLIENT_DISCONNECTED' if clean else 'FAILED'
        checks=iter(allow_checks) if allow_checks is not None else None
        async def consent():return next(checks) if checks is not None else allow
        async def sleep(_):pass
        async def audit(api):
            ev.append('audit'); return slots
        manager=Manager()
        return await acquire(authorized=consent, manager_factory=lambda:manager,
            activate_manager=lambda m:None,proxy_factory=Proxy,
            client_factory=lambda *a,**k:Client(),session_factory=Session,
            require_backend=lambda *a:object() if backend else None,classify=lambda *a,**k:classification,
            target_mac=target,target_rmi=rmi,client_id='123',sleep=sleep,verify_proxy_slots=audit if slots is not None else None,
            confirm_transient=(lambda client,stage,exc: proof) if proof is not None else None)
    async def test_unapproved_touch_nothing(self):
        r=await self.drive(allow=False)
        self.assertEqual(self.events,[])
        self.assertEqual(r['result'],'PV_TRANSPORT_NOT_APPROVED')
    async def test_one_login_one_read_no_clock_set(self):
        r=await self.drive()
        self.assertEqual(self.events,['setup','proxy','find','connect',('session',1,True),'nonce','login','read','close','stop_proxy','stop_manager'])
        self.assertEqual(r['result'],'AC_SINGLE_PROBE_COMPLETE')
        self.assertEqual(r['samples'][0]['ac_power_w'],0)
    async def test_absence_is_bounded_and_clean(self):
        r=await self.drive(seen=False)
        self.assertEqual(self.events.count('find'),9)
        self.assertNotIn('connect',self.events)
        self.assertEqual(r['result'],'TARGET_NOT_VISIBLE')
        self.assertEqual(r['proxy_cleanup'],'DISCONNECTED_AND_SCANNER_GONE')
    async def test_wrong_device_not_connected(self):
        r=await self.drive(address='02:00:00:00:00:02')
        self.assertNotIn('connect',self.events)
        self.assertEqual(r['result'],'TARGET_MISMATCH')
    async def test_failed_cleanup_discards_measurement(self):
        r=await self.drive(clean=False)
        self.assertEqual(r['result'],'CLEANUP_UNVERIFIED')
        self.assertEqual(r['samples'],[])

    async def test_missing_backend_never_connects(self):
        r=await self.drive(backend=False)
        self.assertNotIn("connect",self.events)
        self.assertIn("stop_proxy",self.events)
        self.assertIn("stop_manager",self.events)
        self.assertEqual(r["samples"],[])

    async def test_nonce_cleanup_error_still_stops_proxy_and_manager(self):
        r=await self.drive(nonce_cleanup=False)
        self.assertIn("stop_proxy",self.events)
        self.assertIn("stop_manager",self.events)
        self.assertEqual(r["result"],"CLEANUP_UNVERIFIED")
        self.assertEqual(r["samples"],[])

    async def test_revocation_after_connect_prevents_login(self):
        r=await self.drive(allow_checks=(True,True,False))
        self.assertIn("connect",self.events)
        self.assertNotIn("nonce",self.events)
        self.assertNotIn("login",self.events)
        self.assertEqual(r["samples"],[])

    async def test_invalid_rmi_does_not_start_manager(self):
        for rmi in ("1234","RMI-","not-rmi-000000000001",None):
            r=await self.drive(rmi=rmi)
            self.assertEqual(self.events,[])
            self.assertEqual(r["samples"],[])

    async def test_normalizes_synthetic_mac_and_forwards_serial_only(self):
        r=await self.drive(target="02:ab:00:00:00:01",address="02:AB:00:00:00:01")
        self.assertEqual(r["result"],"AC_SINGLE_PROBE_COMPLETE")

    async def test_second_cancellation_cannot_skip_cleanup(self):
        entered=asyncio.Event();closing=asyncio.Event()
        read_wait=asyncio.Event();close_wait=asyncio.Event()
        task=asyncio.create_task(self.drive(read_wait=read_wait,close_wait=close_wait,
                                            read_entered=entered,close_entered=closing))
        await asyncio.wait_for(entered.wait(),1)
        task.cancel()
        await asyncio.wait_for(closing.wait(),1)
        task.cancel()
        await asyncio.sleep(0)
        close_wait.set()
        with self.assertRaises(asyncio.CancelledError):await asyncio.wait_for(task,1)
        self.assertIn("stop_proxy",self.events)
        self.assertIn("stop_manager",self.events)

    async def test_timeout_and_partial_client_cleanup(self):
        original=asyncio.timeout
        with patch("JoEnergy.pv_transport.asyncio.timeout",side_effect=lambda _:original(.01)):
            r=await self.drive(read_wait=asyncio.Event())
        self.assertEqual(r["samples"],[])
        self.assertIn("stop_proxy",self.events)
        self.assertIn("stop_manager",self.events)
        r=await self.drive(connect_fail=True)
        self.assertIn("disconnect",self.events)
        self.assertEqual(r["gatt_cleanup"],"CLIENT_DISCONNECTED")
        self.assertEqual(r["samples"],[])

    async def test_prelogin_link_loss_with_slot_proof_is_recoverable(self):
        for stage in ("connect","nonce"):
            with self.subTest(stage=stage):
                r=await self.drive(fail_stage=stage,slots=True,observation=False)
                self.assertEqual(r["result"],"PV_TRANSIENT_LINK_LOST")
                self.assertEqual(r["failure_stage"],stage)
                self.assertEqual(r["samples"],[])
                self.assertNotIn("login",self.events)
                self.assertLess(self.events.index("audit"),self.events.index("stop_proxy"))
                self.assertNotIn("synthetic private detail",repr(r))

    async def test_uncertain_errors_never_recover(self):
        cases=[
            dict(fail_stage="nonce",slots=False,observation=False),
            dict(fail_stage="nonce",slots=True,observation=False,proof=False),
            dict(fail_stage="nonce",slots=True,observation=False,proof=None),
            dict(fail_stage="nonce",slots=None,observation=False),
            dict(fail_stage="nonce",slots=True,disconnected=False,observation=False),
            dict(fail_stage="nonce",slots=True,fail_type=RuntimeError,observation=False),
            dict(fail_stage="login",slots=True,observation=False),
            dict(fail_stage="read",slots=True,classification="UNUSABLE_REPLY_STOP"),
            dict(fail_stage="read",slots=True,observation=False),
            dict(fail_stage="read",slots=True,classification="LINK_DOWN_BEFORE_REQUEST",clean=False),
        ]
        for options in cases:
            with self.subTest(options=options):
                r=await self.drive(**options)
                self.assertNotEqual(r["result"],"PV_TRANSIENT_LINK_LOST")
                self.assertEqual(r["samples"],[])

    async def test_authenticated_read_loss_needs_matching_evidence(self):
        for c in ("LINK_DOWN_BEFORE_LOCAL_CLEANUP","LINK_DOWN_BEFORE_REQUEST"):
            r=await self.drive(fail_stage="read",slots=True,classification=c)
            self.assertEqual(r["result"],"PV_TRANSIENT_LINK_LOST")
            self.assertEqual(r["failure_stage"],"read")

class SlotAudit(unittest.IsolatedAsyncioTestCase):
    async def test_exact_snapshot_and_unsubscribe(self):
        for free,limit,allocated,expected in [(2,2,[],True),(1,2,[],False),(2,2,[1],False),(True,1,[],False),(0,0,[],False),(2,2,None,False)]:
            stopped=[]
            def subscribe(callback):
                callback(free,limit,allocated)
                return lambda:stopped.append(True)
            api=SimpleNamespace(is_connected=True,subscribe_bluetooth_connections_free=subscribe)
            self.assertIs(await audit_proxy_slots(api),expected)
            self.assertEqual(stopped,[True])

    async def test_disconnected_proxy_denied(self):
        self.assertIs(await audit_proxy_slots(SimpleNamespace(is_connected=False)),False)
