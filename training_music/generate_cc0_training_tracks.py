"""Original JoLight synthetic regression corpus, published with its local renderer."""
from __future__ import annotations
import argparse
from pathlib import Path
import os
import numpy as np
try:
    import soundfile as sf
except Exception as exc:
    raise SystemExit("soundfile fehlt: pip install -r requirements.txt") from exc

SR=48000

NOTES={
    'C3':130.8128,'D3':146.8324,'E3':164.8138,'F3':174.6141,'G3':195.9977,'A3':220.0,'B3':246.9417,
    'C4':261.6256,'D4':293.6648,'E4':329.6276,'F4':349.2282,'G4':391.9954,'A4':440.0,'B4':493.8833,
}

def env_decay(t, start, tau):
    x=t-start
    out=np.zeros_like(t)
    mask=x>=0
    out[mask]=np.exp(-x[mask]/tau)
    return out

def tone(t,f,phase=0.0):
    return np.sin(2*np.pi*f*t+phase)

def softclip(x):
    return np.tanh(x*1.25)*0.72

def section_gain(t, spans):
    g=np.zeros_like(t)
    for a,b,val in spans:
        mask=(t>=a)&(t<b); g[mask]=val
    # 120ms smoothing
    n=max(3,int(.12*SR)); k=np.ones(n,dtype=np.float32)/n
    return np.convolve(g,k,mode='same')

def drum_track(t,bpm,kick=1.0,snare=.7,hat=.25,half_time=False):
    beat=60.0/bpm; y=np.zeros_like(t)
    total=int(t[-1]/beat)+2
    rng=np.random.default_rng(20260819+int(bpm))
    for i in range(total):
        s=i*beat
        e=env_decay(t,s,.07)
        # downward-ish kick through two fixed components
        y += kick*e*(.78*tone(t,58,s*3)+.22*tone(t,92,s*7))
        if i%2==1 and (not half_time or i%4==2):
            e2=env_decay(t,s,.095)
            noise=rng.standard_normal(t.shape).astype(np.float32)
            # deterministic noise multiplied by short envelope; low amplitude
            y += snare*e2*(.16*tone(t,190)+.09*noise)
        hs=s+beat/2
        eh=env_decay(t,hs,.025)
        y += hat*eh*rng.standard_normal(t.shape).astype(np.float32)*.055
    return y

def render_dinner(out):
    dur=30.0; bpm=84.0; t=np.arange(int(dur*SR),dtype=np.float32)/SR
    gain=section_gain(t,[(0,5,.24),(5,20,.48),(20,25,.30),(25,30,.40)])
    chords=[('C3','E3','G3'),('A3','C4','E4'),('F3','A3','C4'),('G3','B3','D4')]
    bar=4*60/bpm; y=np.zeros_like(t)
    for bi in range(int(dur/bar)+1):
        start=bi*bar; chord=chords[bi%len(chords)]
        mask=(t>=start)&(t<start+bar)
        pad=sum(tone(t,NOTES[n],phase=bi*.3)/(j+1) for j,n in enumerate(chord))
        y += mask*pad*.11
        # sparse original three-note motif, intentionally generic
        for j,n in enumerate(chord):
            ns=start+(j+.5)*(bar/4)
            y += env_decay(t,ns,.55)*tone(t,NOTES[n]*2)*.035
    drums=drum_track(t,bpm,kick=.32,snare=.12,hat=.10)
    y=(y+drums)*gain
    sf.write(os.path.join(out,'jolight_cc0_dinner.wav'),softclip(y),SR,subtype='PCM_16')

def render_rock(out):
    dur=30.0; bpm=116.0; t=np.arange(int(dur*SR),dtype=np.float32)/SR
    gain=section_gain(t,[(0,4,.34),(4,15,.62),(15,19,.22),(19,24,.58),(24,30,.88)])
    beat=60/bpm; roots=[NOTES['E3']/2,NOTES['G3']/2,NOTES['A3']/2,NOTES['E3']/2]
    y=np.zeros_like(t)
    for i in range(int(dur/beat)+2):
        s=i*beat; f=roots[(i//4)%len(roots)]
        e=env_decay(t,s,.32)
        # power-chord-like additive waveform, no sampled/copyrighted material
        guitar=(tone(t,f)+.62*tone(t,f*1.5)+.40*tone(t,f*2)+.20*tone(t,f*3))
        y += e*guitar*.12
        y += e*tone(t,f/2)*.08
    y += drum_track(t,bpm,kick=.95,snare=.8,hat=.34)
    y*=gain
    sf.write(os.path.join(out,'jolight_cc0_rock.wav'),softclip(y),SR,subtype='PCM_16')

def render_party(out):
    dur=30.0; bpm=128.0; t=np.arange(int(dur*SR),dtype=np.float32)/SR
    # intro/groove -> break -> build -> drop
    gain=section_gain(t,[(0,5,.38),(5,14,.64),(14,19,.16),(19,24,.48),(24,30,.96)])
    beat=60/bpm; y=np.zeros_like(t)
    bass_notes=[NOTES['A3']/4,NOTES['F3']/4,NOTES['C3']/4,NOTES['G3']/4]
    for i in range(int(dur/beat)+2):
        s=i*beat; f=bass_notes[(i//4)%4]
        e=env_decay(t,s,.25)
        y += e*(tone(t,f)+.30*tone(t,f*2))*.13
        # off-beat bright stab
        os_=s+beat/2; eo=env_decay(t,os_,.11)
        chordf=[f*4,f*5,f*6]
        y += eo*sum(tone(t,cf) for cf in chordf)*.025
    drums=drum_track(t,bpm,kick=1.08,snare=.54,hat=.38)
    # ramp extra hats/build from 19-24s
    rng=np.random.default_rng(128128)
    build=np.clip((t-19)/5,0,1)*(t<24)
    hats=rng.standard_normal(t.shape).astype(np.float32)*.012*build
    y=(y+drums+hats)*gain
    sf.write(os.path.join(out,'jolight_cc0_party.wav'),softclip(y),SR,subtype='PCM_16')

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path,help="New local corpus root (must not exist)")
    args=parser.parse_args(argv)
    try:
        # A fresh root prevents replacing or mixing with anyone's existing music.
        args.root.mkdir(exist_ok=False)
        out=args.root/"training_music"/"audio"
        out.mkdir(parents=True,exist_ok=False)
        for render in (render_dinner,render_rock,render_party):
            render(out)
        manifest=Path(__file__).with_name("manifest.json").read_bytes()
        with (out.parent/"manifest.json").open("xb") as target:
            target.write(manifest)
    except (OSError,ValueError,RuntimeError) as exc:
        parser.exit(2,"Corpus generation incomplete; existing roots are never reused.\n")
    print("Three original synthetic tracks generated; local corpus ready.")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
