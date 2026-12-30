# SPDX-License-Identifier: EUPL-1.2
"""Synthetic adapter tests; no host/device reads."""
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from JoHealth import extra_telemetry as x, host_telemetry as h
from JoHealth.snapshot_diagnostics import diagnose

class Provider:
    NIC_DUPLEX_FULL=2
    NIC_DUPLEX_HALF=1
    def __init__(self):
        self.usage_calls=[]
        self.cpu_calls=[]
    def cpu_freq(self): return NS(current=2000,min=0,max=3500)
    def cpu_stats(self): return NS(ctx_switches=15,interrupts=9,soft_interrupts=3)
    def cpu_count(self,logical=True): return 2 if logical else 1
    def cpu_percent(self,*,interval,percpu=False):
        self.cpu_calls.append((interval,percpu))
        return [25,75] if percpu else 50
    def pids(self): return [1,2]
    def net_if_stats(self):
        item=NS(isup=True,speed=1000,mtu=1500,duplex=2)
        return {'lo':item,'eth-demo':item,'../private':item}
    def swap_memory(self): return NS(used=10,total=50,sin=2,sout=0,percent=20)
    def disk_partitions(self,all=False):
        return [NS(mountpoint='/',fstype='ext4'),
                NS(mountpoint='/mnt/choice',fstype='ext4'),
                NS(mountpoint='/mnt/other',fstype='ext4'),
                NS(mountpoint='/mnt/nas',fstype='nfs'),
                NS(mountpoint='/mnt/tmp',fstype='tmpfs')]
    def disk_usage(self,mountpoint):
        self.usage_calls.append(mountpoint)
        return NS(total=100,used=40,free=60,percent=40)
    def sensors_fans(self): return {}
    def disk_io_counters(self,perdisk=True):
        return {'sda':NS(read_bytes=10,write_bytes=0,read_count=2,write_count=0)}
    def net_io_counters(self,pernic=True):
        counter=NS(bytes_sent=0,bytes_recv=5,errin=0,errout=0,dropin=0,dropout=0,
                   packets_sent=0,packets_recv=1)
        return {'eth-demo':counter,'lo':counter}
    def virtual_memory(self): return NS(percent=94,used=94)
    def boot_time(self): return 100

class ExtraTelemetryTests(unittest.TestCase):
    def setUp(self): self.provider=Provider()
    def test_result_shape(self):
        result=x.collect(self.provider,reader=lambda _: '1')
        for k in ('cpu','network_links','mounts','swap_io','ac_power_meter'):
            self.assertIn(k,result)
        self.assertFalse(result['ac_power_meter']['available'])
        self.assertEqual(len(result['cpu']['per_core_pct']),result['cpu']['logical_cpus'])
    def test_missing_sysfs_is_unknown(self):
        self.assertIsNone(x.read_sys('/this/path/does/not/exist'))
        for value in (float('nan'),float('inf'),True,10**400):
            with self.subTest(value_type=type(value).__name__):
                self.assertIsNone(x.finite(value))
    def test_network_links_do_not_expose_addresses(self):
        calls=[]
        result=x.links(self.provider,lambda path: calls.append(path) or '1')
        self.assertEqual(calls,['/sys/class/net/eth-demo/carrier'])
        for data in result.values():
            self.assertNotIn('address',data)
            self.assertIn('up',data)
            self.assertIn('speed_mbps',data)
    def test_only_selected_local_mounts_accessed(self):
        result=x.volumes(self.provider,('/mnt/choice','/mnt/nas','/mnt/tmp'))
        self.assertEqual(self.provider.usage_calls,['/mnt/choice'])
        self.assertEqual(set(result),{'/mnt/choice'})
    def test_cpu_uses_a_measured_interval_for_first_call(self):
        x.cpu(self.provider)
        self.assertTrue(all(i is not None and i>0 for i,_ in self.provider.cpu_calls))

class HostTelemetryTests(unittest.TestCase):
    def test_sensors_parser(self):
        sample='{"board":{"Adapter":"ISA","CPU":{"temp1_input":42.5,"temp1_crit":100},"Fan":{"fan1_input":920},"12V":{"in0_input":12.02}}}'
        out=h.sensors(lambda *_:sample)
        self.assertEqual(out['board/CPU/temp1_input'],42.5)
        self.assertEqual(out['board/Fan/fan1_input'],920)
        self.assertEqual(out['board/12V/in0_input'],12.02)
        self.assertNotIn('board/CPU/temp1_crit',out)
    def test_sensors_fallback(self):
        for bad in (None,'[]','{"board":null}','{"board":{"CPU":{"temp1_input":NaN,"temp2_input":true}}}'):
            with self.subTest(bad=bad):
                self.assertEqual(h.sensors(lambda *_:bad),{})
    def test_gpu_fallback(self):
        self.assertFalse(h.gpu(lambda *_:None)['available'])
    def test_gpu_unknown_values_not_nan_and_zero_preserved(self):
        out=h.gpu(lambda *_:'GPU Demo,NaN,0,1,2,0,[N/A],P0,100,200,Inf,3,8')
        self.assertTrue(out['available'])
        self.assertIsNone(out['temp_c'])
        self.assertIsNone(out['vram_util_pct'])
        self.assertEqual(out['power_w'],0)
        json.dumps(out,allow_nan=False)
    def test_multiple_gpus_not_silently_reported_as_one(self):
        line='GPU Demo,40,0,1,2,0,0,P0,100,200,0,3,8'
        self.assertFalse(h.gpu(lambda *_:line+'\n'+line)['available'])
    def test_command_function_rejects_non_reader_without_execution(self):
        with patch.object(h.subprocess,'run') as invoke:
            self.assertIsNone(h.cmd(['not-a-telemetry-reader']))
            invoke.assert_not_called()
    def test_unavailable_optional_provider_sections_do_not_erase_readable_sample(self):
        class DeniedProvider(Provider):
            def sensors_fans(self): raise OSError("not available")
            def cpu_freq(self): raise OSError("not available")
            def net_if_stats(self): raise OSError("not available")
            def disk_partitions(self,all=False): raise OSError("not available")
        with patch.object(x,'read_sys',return_value=None):
            data=h.sample(DeniedProvider(),command=lambda *_:None,now=200)
        self.assertEqual(data['cpu_pct'],50)
        self.assertEqual(data['mem_pct'],94)
        self.assertIsNone(data['extra']['fan_rpm_available'])
        self.assertIsNone(data['extra']['cpu']['frequency_mhz'])
        self.assertEqual(data['extra']['network_links'],{})
        self.assertEqual(data['storage'],{})

    def test_synthetic_snapshot_compatible_with_public_diagnostics(self):
        provider=Provider()
        with patch.object(h.os,'getloadavg',return_value=(0.1,0.2,0.3)), \
             patch.object(x,'read_sys',return_value=None):
            data=h.sample(provider,command=lambda *_:None,now=200)
        report=diagnose(data,as_of=200)
        self.assertEqual(data['cpu_pct'],50)
        self.assertEqual(data['network']['eth-demo']['sent'],0)
        self.assertEqual(data['disk_io']['sda']['write_bytes'],0)
        self.assertEqual(data['storage']['/']['used_pct'],40)
        self.assertFalse(data['gpu']['available'])
        self.assertIsInstance(report,dict)
        json.dumps(data,allow_nan=False)

if __name__=='__main__':unittest.main()
