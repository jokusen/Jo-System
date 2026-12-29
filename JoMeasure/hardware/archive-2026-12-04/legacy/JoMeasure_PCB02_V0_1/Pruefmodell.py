"""Ideal linear small-signal model; NOT a SPICE model or hardware test."""
import math, json, cmath
from pathlib import Path
p=Path(__file__).parent
n=json.loads((p/'Netze.json').read_text())
prev=p.parent/'JoMeasure_PCB01_V0_2'/'Netze.json'
assert n['U1']['pins']==dict(zip(map(str,range(1,9)),['RG1','IN_N','IN_P','VN15','AGND','PRE_OUT','VP15','RG2']))
assert n['J7']['pins']=={'1':'MIC_LINE','2':'AGND'}
assert n['J6']['pins']=={'1':'MIC_LINE','2':'AGND','3':'LEVEL'}
if prev.exists():
    assert json.loads(prev.read_text())['J3']['pins']=={'1':'MIC_IN','2':'AGND'}
    print('PCB01 J3 checked: MIC_LINE -> MIC_IN; AGND -> AGND')
else: print('PCB01 not local: interface checked against documented pinout only')
for i in range(1,5):
    expected={1:('VP15','IN_P'),2:('IN_P','VN15'),3:('VP15','IN_N'),4:('IN_N','VN15')}[i]
    assert tuple(n[f'D{i}']['pins'].values())==expected
print('INA217 pins, output mute and clamp orientation: logical checks passed')
par=lambda a,b:a*b/(a+b)
gains=[(0,None),(10,4640),(20,1110),(30,327),(40,101),(50,31.6),(60,10)]
for db,r in gains:
    g=1 if r is None else 1+10000/r
    err=20*math.log10(g)-db
    assert abs(err)<0.05
    print(f'Gain {db:2} dB: {g:9.4f} x, error {err:+.4f} dB (ideal IC)')
def transfer(f,zin,pad):
    # Symmetric microphone: half-circuit, 100 ohm source per leg
    zc=1/(2j*math.pi*f*47e-6)
    branch=zc+47+2200
    zload=par(6810,branch)
    vin=zload/(100+zload)*2200/branch
    # INA output ideal, both pad branches present, selected one loaded
    rload=par(100000,820+zin)
    if pad:
        bottom=par(1000,rload); zo=par(100000,9100+bottom); div=bottom/(9100+bottom)
    else:
        zo=par(par(100000,10100),100+rload); div=rload/(100+rload)
    vout=zo/(zc+zo)*div*zin/(820+zin)
    return vin*vout
for z in [5000,10000,47000,100000]:
    for pad in [False,True]:
        ref=transfer(1000,z,pad)
        delta=20*math.log10(abs(transfer(20,z,pad)/ref))
        phase=cmath.phase(transfer(20,z,pad)/ref)*180/math.pi
        print(f'Zin {z/1000:g}k, pad {pad}: 1kHz gain {20*math.log10(abs(ref)):+.3f} dB; 20Hz rel {delta:+.4f} dB, phase {phase:+.3f} deg')
        assert abs(delta)<.1
# P48 conservative first estimates, not fault validation
for v in [48,52.8]:
    print(f'P48 {v:g}V: feed short {v/6810*1000:.2f}mA per leg, {v*v/6810:.3f}W per resistor, capacitor energy {0.5*56.4e-6*v*v*1000:.1f}mJ per leg at +20% C')
    assert v*v/6810<.6
v=52.8; c=56.4e-6; cr=4700e-6*.8
print(f'Ideal two-capacitor rail charge bound (no regulator/ESR model): {2*c*(v-15)/cr:.2f}V increment; not a protection pass')
tau=2*c*(10000+6810/2+2200/2+47/2)
print(f'Approx common-mode discharge tau {tau:.2f}s; 10s residual {v*math.exp(-10/tau):.3f}V, verify both pins in practice')
for spl in [60,80,94,100,110,120,128]:
    v=.014*10**((spl-94)/20)
    print(f'{spl}dB SPL: open-circuit mic {v*1000:.2f} mVrms')
print('All numerical assertions passed. No ERC, SPICE, noise, distortion or fault validation.')
