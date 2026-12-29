# SPDX-License-Identifier: EUPL-1.2
import unittest
from types import SimpleNamespace
from JoEnergy.pv_transport import acquire

class TestTransport(unittest.IsolatedAsyncioTestCase):
    async def drive(self,*,allow=True,seen=True,address='TARGET',clean=True,backend=True,nonce_cleanup=True,allow_checks=None):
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

            async def connect(self):ev.append('connect')
            async def async_extract_enc_rand(self):ev.append('nonce')
        class Session:
            first_read={}
            def __init__(self,client,**kw):
                ev.append(('session',kw['read_limit'],kw['request_time_fields']))
            async def login(self):ev.append('login');return 'LOGIN_CONFIRMED'
            async def read_once(self):ev.append('read');return 'AC_SAMPLE_NOT_PERSISTED',{'ac_power_w':0,'observed_at_utc':'2026-12-10T12:00:00+00:00'}
            async def close(self):ev.append('close');return 'CLIENT_DISCONNECTED' if clean else 'FAILED'
        checks=iter(allow_checks) if allow_checks is not None else None
        async def consent():return next(checks) if checks is not None else allow
        async def sleep(_):pass
        manager=Manager()
        return await acquire(authorized=consent, manager_factory=lambda:manager,
            activate_manager=lambda m:None,proxy_factory=Proxy,
            client_factory=lambda *a,**k:Client(),session_factory=Session,
            require_backend=lambda *a:object() if backend else None,classify=lambda *a,**k:'VALID_REPLY',
            target_mac='TARGET',target_rmi='rmi-example',client_id='123',sleep=sleep)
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
        r=await self.drive(address='OTHER')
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
