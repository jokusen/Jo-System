# SPDX-License-Identifier: EUPL-1.2
from copy import deepcopy
import unittest
from unittest.mock import patch
from JoLamp.hybrid.artnet_frame import frame
from JoLamp.hybrid.preview_frames import compose, preview_packets
from JoLight.artdmx import decode_packet
from JoLight.music_research.dramaturgy_preview import compare, synthetic_rows

ACTIVE=dict(reserved_universes={11},output_enabled=True,show_active=True,blackout=False)

class ComposerTests(unittest.TestCase):
    def test_original_two_groups_and_packet_codec(self):
        p=frame(mode=128,dimmer=12,color=(255,100,20,0))
        data=compose([(11,1,p),(11,180,p)],**ACTIVE)[11]
        self.assertEqual(len(data),512)
        self.assertEqual(data[:179],data[179:358])
        self.assertEqual(data[358:],bytes(154))
        packet=decode_packet(preview_packets({11:data})[11])
        self.assertEqual(packet.data,data)
        self.assertEqual(packet.universe,11)
    def test_no_partial_universe_when_ramp_command_absent_and_dark_override(self):
        p=frame(mode=128,dimmer=5)
        self.assertEqual(compose([(11,1,None),(11,180,None)],**ACTIVE),{})
        with self.assertRaises(ValueError):compose([(11,1,p),(11,180,None)],**ACTIVE)
        dark=compose([(11,1,None),(11,180,None)],reserved_universes={11})[11]
        self.assertEqual(dark[:2],b"\x00\x40");self.assertEqual(dark[179:181],b"\x00\x40")
        self.assertEqual(dark[2:6],bytes(4))
        self.assertEqual(dark[:179],dark[179:358])
    def test_forbidden_patch_and_mode(self):
        p=frame(mode=128,dimmer=5)
        for entries in ([(11,1,p),(11,179,p)],[(12,1,p)],[(11,335,p)],
                        [(11,1,frame(mode=192,dimmer=5))],[(11,1,frame(mode=128,dimmer=0))],
                        [(11,1,frame(mode=64,dimmer=1))],[(11,1,frame(mode=64,color=(1,0,0,0)))]):
            with self.assertRaises(ValueError):compose(entries,**ACTIVE)

class PreviewTests(unittest.TestCase):
    def test_blackout_release_and_explicit_restart_virtual_only(self):
        rows=synthetic_rows(120)
        with patch("socket.socket",side_effect=AssertionError("network forbidden")):
            got=compare(rows,blackout_plan=(30,40,50))
        self.assertFalse(got["hardware_output"])
        self.assertFalse(got["live_verified"])
        self.assertTrue(got["final_dark"])
        self.assertTrue(got["final_group_dark_preview"])
        self.assertEqual(got["counts"]["active_ticks"],100)
        self.assertEqual(got["counts"]["dark_ticks"],20)
        self.assertEqual(got["counts"]["blackout"],1)
        self.assertEqual(got["counts"]["release_stopped"],1)
        self.assertEqual(got["counts"]["explicit_restart"],1)
        self.assertEqual(sum(got["methods"]["candidate"]["ticks_by_section"].values()),100)
        self.assertEqual(sum(got["methods"]["legacy"]["ticks_by_section"].values()),100)
        self.assertEqual(got["methods"]["candidate"]["hazer_nonzero"],0)
        self.assertEqual(got["methods"]["candidate"]["group_mismatch"],0)
    def test_invalid_times_and_plan_rejected_before_render(self):
        rows=synthetic_rows(60)
        for bad in ((10,20,20),(0,10,20),(10,20,60), (True,20,30)):
            with self.assertRaises(ValueError):compare(rows,blackout_plan=bad)
        corrupt=deepcopy(rows);corrupt[3]["features"]["timestamp"]=corrupt[2]["features"]["timestamp"]
        with patch("JoLight.music_research.dramaturgy_preview.make",side_effect=AssertionError("should validate first")):
            with self.assertRaises(ValueError):compare(corrupt)
    def test_both_virtual_engines_cleaned_even_if_one_fails(self):
        from JoLight.music_research import dramaturgy_preview as module
        original=module.dark
        called=[]
        def one_failure(engine):
            called.append(engine)
            original(engine)
            if len(called)==1:raise RuntimeError("synthetic cleanup error")
        with patch.object(module,"dark",one_failure):
            with self.assertRaisesRegex(ValueError,"cleanup"):compare(synthetic_rows(5))
        self.assertEqual(len(called),2)
        self.assertTrue(all(not engine.state.show_active and engine.sender.last==bytes(512) for engine in called))
    def test_fire_command_gate_is_checked_before_dark_override(self):
        from JoLamp.hybrid.musicfire import FireCommand
        from JoLight.music_research.dramaturgy_preview import _group
        with self.assertRaisesRegex(ValueError,"gate"):_group(FireCommand(mode=128,dimmer=12),False)
        self.assertIsNotNone(_group(FireCommand(),False))
    def test_source_features_cannot_inject_beat_or_manual_section(self):
        rows=synthetic_rows(200)
        for r in rows:r["features"].update(section="drop",beat=True,beat_confidence=1.,downbeat=True,rhythm_observed=True)
        got=compare(rows)
        self.assertEqual(got["counts"]["energy_only_ticks"],200)
        self.assertEqual(got["methods"]["candidate"]["accent_nonzero"],0)
        self.assertEqual(got["methods"]["candidate"]["strobe_nonzero"],0)
        self.assertNotIn("drop",got["methods"]["candidate"]["ticks_by_section"])

if __name__=="__main__":unittest.main()
