# SPDX-License-Identifier: EUPL-1.2-or-later
"""Synthetic PCM through actual pinned JoLight analyzer, offline only."""
import unittest, statistics
import numpy as np
from JoLamp.hybrid.musicfire import MusicFire
from JoLight.audio import AudioAnalyzer
from JoLight.structure import MusicStructureTracker

class SyntheticAudioPipeline(unittest.TestCase):
 def test_original_synthetic_audio_pipeline(self):
    a=AudioAnalyzer();s=MusicStructureTracker();m=MusicFire();m.start(0)
    rate=48000;n=2048;dt=n/rate;rows=[]
    for i in range(1,1+int(24/dt)):
        t=i*dt
        tt=t+np.arange(n)/rate
        phase=np.mod(tt,.5)
        if t<4 or 10<=t<14 or t>=20:
            section="silence"; pcm=np.zeros(n)
        elif t<10:
            section="quiet"; pcm=.025*np.sin(2*np.pi*440*tt)+.06*np.exp(-phase/.045)*np.sin(2*np.pi*80*tt)
        else:
            section="energetic"; pcm=.17*np.sin(2*np.pi*440*tt)+.5*np.exp(-phase/.055)*np.sin(2*np.pi*80*tt)+.07*np.sin(2*np.pi*3500*tt)
        f=a.process_block(pcm.astype(np.float32),timestamp=t)
        label,conf=s.update(f,t)
        f.section=label; f.structure_confidence=conf
        c=m.update(f,t,output_enabled=True,show_active=True,blackout=False)
        assert c.mode==128 and 0<=c.dimmer<=28 and 0<=c.speed<=255 and 0<=c.intensity<=255
        rows.append(dict(t=round(t,4),segment=section,beat=bool(f.beat),energy=f.energy,bpm=f.bpm,section=label,dim=c.dimmer,speed=c.speed,intensity=c.intensity))
    def stats(lo,hi):
        r=[x for x in rows if lo<=x["t"]<hi]
        return dict(frames=len(r),beats=sum(x["beat"] for x in r),mean_dim=round(statistics.mean(x["dim"] for x in r),2),mean_intensity=round(statistics.mean(x["intensity"] for x in r),2),mean_speed=round(statistics.mean(x["speed"] for x in r),2))
    result={"frames":len(rows),"initial_silence":stats(2,4),"quiet":stats(7,10),"energetic":stats(17,20),"ending_silence":stats(23,24),"transport":"NONE"}
    assert result["energetic"]["mean_intensity"]>result["initial_silence"]["mean_intensity"]+20
    assert result["ending_silence"]["mean_intensity"]<result["energetic"]["mean_intensity"]-20
    assert result["energetic"]["beats"]>0
    assert result["energetic"]["mean_intensity"]>result["quiet"]["mean_intensity"]+15
