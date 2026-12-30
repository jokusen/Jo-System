# SPDX-License-Identifier: EUPL-1.2
import json
from pathlib import Path
import tempfile
import unittest
from JoEnergy import pc_status


class PCStatusTests(unittest.TestCase):
    def test_original_update_evidence_and_unfinished_run(self):
        value=pc_status.parse_updates({"settings":'APT::Periodic::Unattended-Upgrade "1";',
          "config":'Unattended-Upgrade::Automatic-Reboot "false";',
          "log":'2026-01-01 06:00:00 INFO Starting unattended upgrades script\n'
                '2026-01-01 06:01:00 INFO All upgrades installed\n'
                '2026-01-02 06:00:00 INFO Skript für automatische Systemaktualisierung wird gestartet\n',
          "reboot_required":False})
        self.assertIs(value['enabled'],True);self.assertIs(value['automatic_reboot'],False)
        self.assertIs(value['reboot_required'],False)
        self.assertEqual(value['last_start'],'2026-01-02 06:00:00')
        self.assertEqual(value['last_result'],'2026-01-01 06:01:00')
        self.assertIs(value['result_since_start'],False)

    def test_missing_commented_conflicting_and_bad_evidence_unknown(self):
        missing=pc_status.parse_updates({})
        self.assertIsNone(missing['enabled']);self.assertIsNone(missing['automatic_reboot'])
        self.assertIsNone(missing['reboot_required']);self.assertIsNone(missing['result_since_start'])
        v=pc_status.parse_updates({"settings":'// APT::Periodic::Unattended-Upgrade "1";\n'
              'APT::Periodic::Unattended-Upgrade "0";\nAPT::Periodic::Unattended-Upgrade "1";\n',
              "config":'/*\nUnattended-Upgrade::Automatic-Reboot "true";\n*/',
              "log":'2026-02-31 06:00:00 INFO All upgrades installed\n',"reboot_required":1})
        self.assertIsNone(v['enabled']);self.assertIsNone(v['automatic_reboot'])
        self.assertIsNone(v['last_result']);self.assertIsNone(v['reboot_required'])

    def test_log_same_second_order_and_false_success_phrase(self):
        v=pc_status.parse_updates({'log':'2026-01-01 06:00:00 INFO All upgrades installed\n'
             '2026-01-01 06:00:00 INFO Starting unattended upgrades script\n'
             '2026-01-01 06:01:00 INFO not All upgrades installed\n'})
        self.assertEqual(v['last_result'],'2026-01-01 06:00:00')
        self.assertIs(v['result_since_start'],False)
        v=pc_status.parse_updates({'settings':'APT::Periodic::Unattended-Upgrade "1";\n'
             '#clear APT::Periodic::Unattended-Upgrade;\n'})
        self.assertIsNone(v['enabled'])

    def test_parent_clear_directives_and_case_variants(self):
        for parent in ('APT::Periodic','APT','apt::periodic'):
            with self.subTest(parent=parent):
                evidence={'settings':f'APT::Periodic::Unattended-Upgrade "1";\n#clear {parent};'}
                self.assertIsNone(pc_status.parse_updates(evidence)['enabled'])
        v=pc_status.parse_updates({'config':'Unattended-Upgrade::Automatic-Reboot "true";\n#clear Unattended-Upgrade;'})
        self.assertIsNone(v['automatic_reboot'])
        v=pc_status.parse_updates({'settings':'APT::Periodic::Unattended-Upgrade "1";\n#clear Acquire;'})
        self.assertIs(v['enabled'],True)
        v=pc_status.parse_updates({'settings':'APT::Periodic::Unattended-Upgrade "1";\napt::periodic::unattended-upgrade "0";'})
        self.assertIsNone(v['enabled'])

    def test_nested_or_inline_conflicting_setting_is_unknown(self):
        direct='APT::Periodic::Unattended-Upgrade "1";\n'
        for nested in ('APT { Periodic { Unattended-Upgrade "0"; }; };',
                       'APT::Periodic {\n "Unattended-Upgrade" "0";\n};',
                       'Other "1"; #clear APT::Periodic;'):
            with self.subTest(nested=nested):
                self.assertIsNone(pc_status.parse_updates({'settings':direct+nested})['enabled'])
        config='Unattended-Upgrade::Automatic-Reboot "false";\nUnattended-Upgrade { Automatic-Reboot "true"; };'
        self.assertIsNone(pc_status.parse_updates({'config':config})['automatic_reboot'])
        self.assertIs(pc_status.parse_updates({'config':'Unattended-Upgrade::Automatic-Reboot "false";\nAutomatic-Reboot-Time "02:00";'})['automatic_reboot'],False)

    def test_original_legacy_copy_displays_zeros_not_host_or_paths(self):
        raw={"as_of":"2026-01-01T10:00:00Z","host":"private-machine","cpu_percent":0,
             "memory":{"used_percent":0,"used_bytes":0,"total_bytes":1024},
             "temperatures":{"cpu_c":85,"disk_c":None},
             "volumes":[{"name":"Example volume","path":"/private/path","mounted":True,"used_percent":90}],
             "interfaces":[{"name":"Example link","state":"up","rx_bytes":0,"tx_bytes":2}],
             "services":[{"name":"Example service","state":"active","service":"private.service"}],
             "updates":{"enabled":True,"automatic_reboot":False,"reboot_required":False}}
        out=pc_status.build_copy(raw);r=out['pc']
        self.assertEqual(out['schema'],'joenergy.pc-copy/v1');self.assertEqual(r['cpu_percent'],0)
        self.assertEqual(r['memory']['used_bytes'],0);self.assertEqual(r['interfaces'][0]['rx_bytes'],0)
        self.assertEqual(len(r['alerts']),2);self.assertEqual(r['updates']['evidence'],'legacy_report')
        self.assertNotIn('private-machine',json.dumps(out));self.assertNotIn('/private/path',json.dumps(out));self.assertNotIn('private.service',json.dumps(out))

    def test_missing_and_invalid_values_not_healthy(self):
        out=pc_status.build_copy({'as_of':'2026-01-01T00:00:00Z','cpu_percent':True,
            'memory':{'used_percent':101},'volumes':[{'name':'Example','mounted':None,'used_percent':0}],
            'services':[{'name':'Unknown','state':'unrecognized'}]})['pc']
        self.assertIsNone(out['cpu_percent']);self.assertIsNone(out['memory']['used_percent'])
        self.assertIsNone(out['volumes'][0]['mounted']);self.assertIsNone(out['volumes'][0]['used_percent'])
        self.assertEqual(out['services'][0]['state'],'unknown');self.assertEqual(out['alerts'],[])
        self.assertIsNone(out['updates']['enabled'])

    def test_reuses_public_health_snapshot(self):
        raw={'ts':1767225600,'cpu_pct':27,'mem_pct':36,'mem_used_bytes':1234,'uptime_sec':0,'load':[1,2,3],
             'sensors':{'coretemp-a/Package id 0/temp1_input':40.,'coretemp-b/Package id 1/temp2_input':45.,
                        'nvme-a/Composite/temp1_input':38.},
             'network':{'en0':{'recv':12,'sent':15}},'services':{},
             'extra':{'cpu':{'logical_cpus':4},'swap_io':{'used_bytes':0,'total_bytes':0},
                      'mounts':{'/example':{'total_bytes':100,'free_bytes':20,'used_bytes':80,'used_percent':80}},
                      'network_links':{'en0':{'up':True}}}}
        r=pc_status.build_copy(raw,source='johealth',update_evidence={'settings':'APT::Periodic::Unattended-Upgrade "0";'})['pc']
        self.assertEqual(r['cpu_percent'],27);self.assertEqual(r['cpu_cores'],4)
        self.assertEqual(r['temperatures'],{'cpu_c':45.,'disk_c':38.})
        self.assertIsNone(r['memory']['total_bytes']);self.assertEqual(r['memory']['swap_used_bytes'],0)
        self.assertEqual(r['interfaces'][0]['rx_bytes'],12);self.assertEqual(r['volumes'][0]['available_bytes'],20)
        self.assertEqual(r['services'],[]);self.assertIs(r['updates']['enabled'],False)
        self.assertEqual(r['updates']['evidence'],'copied_config')

    def test_cli_create_only_and_invalid_copy(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'in.json';target=Path(d)/'out.json'
            source.write_text('{"as_of":"2026-01-01T00:00:00Z"}')
            self.assertEqual(pc_status.main([str(source),'--output',str(target)]),0)
            before=target.read_bytes();self.assertEqual(pc_status.main([str(source),'--output',str(target)]),2)
            self.assertEqual(target.read_bytes(),before)
            source.write_text('{"as_of":"2026-01-01T00:00:00Z","as_of":"2026-01-01T00:00:00Z"}')
            self.assertEqual(pc_status.main([str(source),'--output',str(Path(d)/'bad.json')]),2)
            self.assertFalse((Path(d)/'bad.json').exists())
