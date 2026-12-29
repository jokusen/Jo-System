import unittest

from JoLight.engine import LightingEngine
from JoLight.fixtures import FixturePatch, PROFILES
from JoLight.generic_profiles import GenericChannel, GenericFixtureProfile
from JoLight.models import ShowIntent
from JoLight.outputs import NullOutput

def synthetic_patch():
    return [FixturePatch('Synthetic spot', 'spotone_11', 1),
            FixturePatch('Synthetic wash', 'washq_14', 20),
            FixturePatch('Synthetic haze', 'hz200_2', 50)]


class CountingOutput(NullOutput):
    def __init__(self):
        super().__init__(); self.frames=[]
    def send(self,dmx):
        super().send(dmx); self.frames.append(bytes(dmx))


class SafetyAuditTests(unittest.TestCase):
    def _engine_with_real_frame(self):
        patch=synthetic_patch()
        out=CountingOutput(); eng=LightingEngine(patch,out)
        intent=ShowIntent(mode='Party',scene='Party',intensity=.8,movement=.4,target_pan=.61,target_tilt=.43)
        frame=eng.render_frame(intent,1.0)
        eng._last_transmitted_dmx=bytes(frame)
        eng._has_transmitted_frame=True
        eng._has_transmitted_reference=True
        eng.state.last_dmx=bytes(frame)
        eng.state.output_enabled=True
        return eng,out,frame

    def test_safe_dark_ignores_preview_only_pan_tilt(self):
        patch=synthetic_patch()
        eng=LightingEngine(patch,CountingOutput())
        preview=eng.render_frame(ShowIntent(intensity=.8,target_pan=.8,target_tilt=.2),1.0)
        eng.state.last_dmx=bytes(preview)
        dark=eng.safe_dark_frame()
        p=patch[0]; start=p.address-1
        self.assertEqual(dark[start],0)
        self.assertFalse(eng.has_transmitted_frame)

    def test_blackout_cancels_test_override(self):
        eng,out,_=self._engine_with_real_frame()
        test=bytearray(eng.safe_dark_frame()); test[7]=200
        eng.set_test_override(test)
        self.assertTrue(eng.test_override_active)
        eng.set_blackout(True)
        self.assertFalse(eng.test_override_active)
        self.assertTrue(eng.state.blackout)
        self.assertGreaterEqual(len(out.frames),1)
        self.assertEqual(out.frames[-1][7],0)

    def test_override_refused_during_blackout(self):
        patch=synthetic_patch()
        eng=LightingEngine(patch,CountingOutput())
        eng.set_blackout(True)
        with self.assertRaises(RuntimeError):
            eng.set_test_override(bytes(512))

    def test_disable_output_safely_darkens_then_disables(self):
        eng,out,frame=self._engine_with_real_frame()
        p=eng.patches[0]; start=p.address-1
        eng.disable_output_safely()
        self.assertFalse(eng.state.output_enabled)
        self.assertGreaterEqual(len(out.frames),1)
        self.assertEqual(out.frames[-1][start],frame[start])      # pan preserved
        self.assertEqual(out.frames[-1][start+2],frame[start+2]) # tilt preserved
        self.assertEqual(out.frames[-1][start+7],0)              # dimmer dark

    def test_enable_output_safely_discards_preselected_show_and_sends_nothing(self):
        patch=synthetic_patch()
        out=CountingOutput(); eng=LightingEngine(patch,out)
        eng.activate_show()
        eng.set_intent(eng.latest_features, ShowIntent(mode='Party',scene='Party',intensity=.9,movement=.7))
        eng.start()
        try:
            import time
            time.sleep(.04)
            self.assertEqual(out.frames,[])
            eng.enable_output_safely()
            time.sleep(.08)
            self.assertTrue(eng.state.output_enabled)
            self.assertFalse(eng.state.show_active)
            self.assertEqual(out.frames,[], 'Arming output must never resume a show selected while output was off')
        finally:
            eng.stop()

    def test_enable_output_safely_clears_stale_test_override(self):
        patch=synthetic_patch()
        out=CountingOutput(); eng=LightingEngine(patch,out)
        eng.set_test_override(bytes(512))
        self.assertTrue(eng.test_override_active)
        eng.enable_output_safely()
        self.assertFalse(eng.test_override_active)
        self.assertTrue(eng.state.output_enabled)
        self.assertFalse(eng.state.show_active)
        self.assertEqual(out.frames,[])

    def test_disable_output_before_first_frame_sends_nothing(self):
        patch=synthetic_patch()
        out=CountingOutput(); eng=LightingEngine(patch,out); eng.state.output_enabled=True
        eng.disable_output_safely()
        self.assertEqual(out.frames,[])
        self.assertFalse(eng.state.output_enabled)

    def test_cancel_override_is_synchronous(self):
        eng,out,_=self._engine_with_real_frame()
        test=bytearray(eng.safe_dark_frame()); test[7]=180
        eng.set_test_override(test)
        eng.cancel_test_override(send_dark=True)
        self.assertFalse(eng.test_override_active)
        self.assertEqual(out.frames[-1][7],0)

    def test_public_reference_recipe_is_available_to_engine(self):
        engine=LightingEngine(synthetic_patch(),CountingOutput())
        engine.render_frame(ShowIntent(mode='Party', scene='Party', section='drop'),1.0)
        self.assertEqual(engine.last_fixture_intents['Synthetic spot'].recipe, 'Party Drop')

    def test_normal_show_never_drives_hazer_even_when_legacy_toggle_is_on(self):
        engine=LightingEngine(synthetic_patch(),CountingOutput())
        engine.state.haze_enabled=True
        engine.state.haze_max=1.0
        frame=engine.render_frame(ShowIntent(mode='Party', scene='Party', intensity=.8, haze=1.0), 1.0)
        self.assertEqual(frame[49:51],bytes(2))

    def test_generic_haze_channel_uses_safe_value_not_active_minimum(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-haze','Synthetic haze',2,['haze','fan'],[
            GenericChannel(1,'haze',minimum=10,safe_value=0),
            GenericChannel(2,'fan',minimum=10,safe_value=0)])
        with patch.dict(PROFILES,{'synthetic-haze':profile}):
            engine=LightingEngine([FixturePatch('Synthetic fog','synthetic-haze',1)],CountingOutput())
            frame=engine.render_frame(ShowIntent(haze=1.0),1.0)
            self.assertEqual(frame[:2],bytes(2))

    def test_patch_reload_revokes_queued_calibration_and_previous_owner(self):
        engine=LightingEngine(synthetic_patch(),CountingOutput())
        owner=object()
        engine.acquire_test_override(owner)
        initial=bytearray(512);initial[7]=180
        engine.set_test_override(initial,owner=owner)
        self.assertTrue(engine.test_override_active)
        engine.reload_setup([FixturePatch('Synthetic replacement','washq_14',1)],None)
        self.assertFalse(engine.test_override_active)
        from JoLight.output_ownership import OutputOwner
        self.assertEqual(engine.output_owner,OutputOwner.NONE)
        with self.assertRaises(PermissionError):
            engine.release_test_override(owner)
        with self.assertRaises(PermissionError):
            engine.set_test_override(initial,owner=owner)

    def test_raw_research_frame_is_isolated_and_requires_authorization(self):
        engine=LightingEngine(synthetic_patch(),NullOutput())
        values=list(range(11))
        with self.assertRaises(PermissionError):
            engine.fixture_research_frame('Synthetic spot',values)
        with self.assertRaises(PermissionError):
            engine.fixture_research_frame('Synthetic spot',values,lab_authorized='false')
        frame=engine.fixture_research_frame('Synthetic spot',values,lab_authorized=True,allow_position_takeover=True)
        self.assertEqual(list(frame[:11]),values)
        self.assertEqual(frame[24],0)
        self.assertEqual(frame[25],0)
        self.assertEqual(frame[49:51],bytes(2))

    def test_generic_blackout_resets_control_and_unknown_but_preserves_position(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-control','Synthetic control',4,
            ['position.pan','dimmer'],[GenericChannel(1,'pan'),GenericChannel(2,'dimmer'),
            GenericChannel(3,'constant',safe_value=3),GenericChannel(4,'unknown',safe_value=7)])
        with patch.dict(PROFILES,{'synthetic-control':profile}):
            engine=LightingEngine([FixturePatch('Synthetic','synthetic-control',1)],CountingOutput())
            frame=bytearray(512);frame[:4]=bytes((100,20,255,255))
            engine._last_transmitted_dmx=bytes(frame);engine._has_transmitted_frame=True
            self.assertEqual(engine.safe_dark_frame()[:4],bytes((100,0,3,7)))

    def test_combined_generic_dimmer_fades_from_current_level_without_flash(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-combined','Synthetic',1,['dimmer'],[
            GenericChannel(1,'dimmer_strobe',safe_value=0,params={'dimmer_min':8,'dimmer_max':134})])
        with patch.dict(PROFILES,{'synthetic-combined':profile}):
            engine=LightingEngine([FixturePatch('Synthetic','synthetic-combined',1)],CountingOutput())
            frame=bytearray(512);frame[0]=21
            self.assertLessEqual(engine._fade_frame(frame,.99)[0],21)
            self.assertEqual(engine._fade_frame(frame,1)[0],21)
            frame[0]=250
            self.assertEqual(engine._fade_frame(frame,.99)[0],0)

    def test_master_is_applied_after_fixed_role_intensity(self):
        engine=LightingEngine([FixturePatch('Synthetic work','spotone_11',1,roles=('arbeitslicht',))],CountingOutput())
        engine.state.master_intensity=0
        frame=engine.render_frame(ShowIntent(scene='Arbeitslicht',intensity=.8),10.0)
        self.assertEqual(frame[7],0)
        engine.state.master_intensity=.5
        frame=engine.render_frame(ShowIntent(scene='Arbeitslicht',intensity=.8),10.033)
        self.assertIn(frame[7],range(126,130))

    def test_calibration_without_reference_cannot_move_other_fixtures(self):
        engine=LightingEngine(synthetic_patch()+[FixturePatch('Synthetic effect','superfly_5',70)],CountingOutput())
        with self.assertRaises(PermissionError):
            engine.fixture_test_frame('Synthetic effect',ShowIntent(),allow_position_takeover=False)
        with self.assertRaises(PermissionError):
            engine.fixture_research_frame('Synthetic effect',[0]*5,lab_authorized=True)
        self.assertEqual(len(engine.fixture_test_frame('Synthetic effect',ShowIntent(),allow_position_takeover=True)),512)

    def test_smoothed_speed_change_does_not_jump_phase_at_large_monotonic_time(self):
        engine=LightingEngine([FixturePatch('Synthetic spot','spotone_11',1)],CountingOutput())
        a=engine.render_frame(ShowIntent(movement=.8,movement_speed=.2,position='slow_fan'),1_000_000)
        b=engine.render_frame(ShowIntent(movement=.8,movement_speed=.8,position='slow_fan'),1_000_000+1/30)
        pan=lambda frame:(frame[0]<<8)|frame[1]
        self.assertLess(abs(pan(b)-pan(a)),1000)

    def test_reload_darks_old_patch_before_discarding_last_frame(self):
        engine,out,before=self._engine_with_real_frame()
        engine.activate_show()
        engine.deactivate_show()
        self.assertIsNotNone(engine._show_stop_transition)
        engine.reload_setup([FixturePatch('Synthetic replacement','washq_14',100)],None)
        self.assertEqual(out.frames[-1][7],0)
        self.assertEqual(out.frames[-1][:4],before[:4])
        self.assertFalse(engine.has_transmitted_frame)
        self.assertFalse(engine.state.output_enabled)

    def test_failed_reload_darkening_keeps_old_patch_and_reference(self):
        from unittest.mock import patch
        engine,out,before=self._engine_with_real_frame()
        old=engine.patches
        with patch.object(out,'send',side_effect=OSError('synthetic send failure')):
            with self.assertRaises(OSError):
                engine.reload_setup([FixturePatch('Synthetic replacement','washq_14',100)],None)
        self.assertIs(engine.patches,old)
        self.assertTrue(engine.has_transmitted_frame)
        self.assertEqual(engine.last_transmitted_frame,bytes(before))
        self.assertFalse(engine.state.show_active)

    def test_generic_home_interpolates_full_coarse_fine_position(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-pair','Synthetic',3,['position.pan'],[
            GenericChannel(1,'pan'),GenericChannel(3,'pan_fine'),GenericChannel(2,'dimmer')])
        with patch.dict(PROFILES,{'synthetic-pair':profile}):
            engine=LightingEngine([FixturePatch('Synthetic','synthetic-pair',1)],CountingOutput())
            dark=bytearray(512);dark[0]=0x7f;dark[2]=0xff
            home=bytearray(dark);home[0]=0x80;home[2]=0
            transition={'start':0,'fade':1,'home_time':1,'source':dark,'dark':dark,'home':home}
            values=[]
            for moment in (.01,.49,.5,.51,.99,1.0):
                frame,_=engine._render_show_stop_transition(transition,moment)
                values.append((frame[0]<<8)|frame[2])
            self.assertEqual(values,sorted(values))
            self.assertTrue(all(0x7fff<=v<=0x8000 for v in values))

    def test_no_reference_calibration_uses_declared_safe_values_for_other_nonmoving_fixtures(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-control','Synthetic control',1,[],[
            GenericChannel(1,'constant',safe_value=42)])
        with patch.dict(PROFILES,{'synthetic-control':profile}):
            engine=LightingEngine([FixturePatch('Synthetic effect','superfly_5',1),
                                    FixturePatch('Synthetic other','synthetic-control',20)],CountingOutput())
            frame=engine.fixture_test_frame('Synthetic effect',ShowIntent())
            self.assertEqual(frame[19],42)

    def test_ambiguous_generic_axis_is_not_moved_during_home_return(self):
        from unittest.mock import patch
        profile=GenericFixtureProfile('synthetic-ambiguous','Synthetic',3,['position.pan'],[
            GenericChannel(1,'pan'),GenericChannel(2,'pan'),GenericChannel(3,'pan_fine')])
        with patch.dict(PROFILES,{'synthetic-ambiguous':profile}):
            engine=LightingEngine([FixturePatch('Synthetic','synthetic-ambiguous',1)],CountingOutput())
            dark=bytearray(512);dark[:3]=bytes((100,101,255))
            home=engine.home_dark_frame(dark)
            self.assertEqual(home[:3],dark[:3])

    def test_generic_rgb_with_master_is_not_double_dimmed(self):
        prof=GenericFixtureProfile('x','x',4,['dimmer','color.rgb'],[
            GenericChannel(1,'dimmer'),GenericChannel(2,'red'),GenericChannel(3,'green'),GenericChannel(4,'blue')])
        patch=FixturePatch('x','x',1)
        vals=prof.render(ShowIntent(intensity=.5,primary=(255,0,0),secondary=(255,0,0)),0,0,patch)
        self.assertIn(vals[0],range(126,130))
        self.assertEqual(vals[1],255)

    def test_generic_rgb_without_master_uses_intensity(self):
        prof=GenericFixtureProfile('x','x',3,['color.rgb'],[
            GenericChannel(1,'red'),GenericChannel(2,'green'),GenericChannel(3,'blue')])
        patch=FixturePatch('x','x',1)
        vals=prof.render(ShowIntent(intensity=.5,primary=(255,0,0),secondary=(255,0,0)),0,0,patch)
        self.assertIn(vals[0],range(126,130))

    def test_blackout_release_does_not_restore_stale_override(self):
        eng,out,_=self._engine_with_real_frame()
        test=bytearray(eng.safe_dark_frame()); test[7]=210
        eng.set_test_override(test)
        eng.set_blackout(True)
        eng.set_blackout(False)
        self.assertFalse(eng.test_override_active)
        self.assertFalse(eng.state.blackout)

    def test_show_off_transition_fades_and_returns_spot_home(self):
        eng,out,frame=self._engine_with_real_frame()
        eng.state.show_active=True
        eng.show_fade_seconds=.10; eng.home_return_seconds=.18
        eng.deactivate_show(send_dark=True)
        self.assertIsNotNone(eng._show_stop_transition)
        tr=eng._show_stop_transition
        mid,_=eng._render_show_stop_transition(tr,tr['start']+.09)
        end,done=eng._render_show_stop_transition(tr,tr['start']+.20)
        self.assertTrue(done)
        start=eng.patches[0].address-1
        self.assertLess(mid[start+7],frame[start+7])
        self.assertEqual(end[start+7],0)
        home_pan=int(round(eng.patches[0].home_pan*65535))
        home_tilt=int(round(eng.patches[0].home_tilt*65535))
        self.assertEqual((end[start]<<8)|end[start+1],home_pan)
        self.assertEqual((end[start+2]<<8)|end[start+3],home_tilt)

    def test_builtin_pan_tilt_use_fine_channels(self):
        patch=synthetic_patch()
        spot=next(p for p in patch if p.profile=='spotone_11')
        vals=PROFILES['spotone_11'].render(ShowIntent(target_pan=.501,target_tilt=.503),0,0,spot)
        self.assertNotEqual(vals[1],0)
        self.assertNotEqual(vals[3],0)


if __name__=='__main__': unittest.main()
