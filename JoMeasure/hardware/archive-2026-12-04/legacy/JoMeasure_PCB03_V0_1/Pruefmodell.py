from math import pi,sqrt,log10
from pathlib import Path
import json,cmath
p=Path(__file__).parent
n=json.loads((p/'Netze.json').read_text())
assert n['U1']=={'1':'IN_PLUS','2':'IN_MINUS','3':'VN18','4':'AMP_RAW','5':'VP18'}
assert n['J4']['1']=='AMP_RAW' and n['J4']['2']=='AMP_A' and n['J5']['1']=='AMP_A'
assert n['R3']=={'1':'AMP_RAW','2':'IN_MINUS'}
assert n['C7']=={'1':'AGND','2':'VN18'}
assert all(not ('AMP_RAW' in a.values() and 'AMP_A' in a.values()) for k,a in n.items() if k!='J4')
print('5/5 statische Netz-/Schnittstellen-Assertions bestanden (kein ERC).')
old=p.parent/'JoMeasure_PCB01_V0_2'/'Netze.json'
if old.exists():
 a=json.loads(old.read_text());assert a['J1']['pins']==n['J5'];print('PCB01 J1: Pin-Netz-Zuordnung stimmt exakt mit PCB03 J5 ueberein.')
else: print('PCB01 Vergleich uebersprungen: Ordner fehlt.')
print('\nIdeales lineares RC-Modell; Quell-R 0/2500 Ohm, normiert pro Stellung auf 1 kHz. Kein LM1875-Makromodell.')
def h(f,rs):
 s=2j*pi*f; z=1/(s*10e-6); load=22000
 hp=load/(rs+z+load)
 # 1M bleeder vernachlaessigt; Quellwiderstand des Potis maximal 2.5k bei idealer Quelle
 fb=1+20000/(1000+1/(s*220e-6));return hp*fb
for rs in [0,2500]:
 for f in [10,20,100,1000,20000,40000]:
  v=h(f,rs)/h(1000,rs);print(f'Rs={rs:4} f={f:5} Hz | {20*log10(abs(v)):+.4f} dB | {cmath.phase(v)*180/pi:+.3f} deg')
print('\nThermisches Idealmodell Klasse B + 100mA Ruhestrom, +/-18V, Ta=40C, 3+1+0.7 K/W. Nur ohmsche Last; keine Freigabe.')
for r,v in [(4,4),(4,8),(8,8),(16,8),(31,8),(27,8)]:
 pk=sqrt(2)*v/r;out=v*v/r;pd=2*18*pk/pi-out+3.6;tj=40+pd*4.7
 print(f'R={r:2} V={v} Vrms | Pout={out:.2f} W | Ipk={pk:.3f} A | Pd={pd:.2f} W | Tj={tj:.1f} C')
print('\nImpedanzmodus: 8 Vrms vor 27R, DUT=0/4/8/16 Ohm')
for r in [0,4,8,16]:
 i=8/(27+r);print(f'DUT={r:2} Ohm | I={i:.3f} Arms | Pref={i*i*27:.3f} W | Pdut={i*i*r:.3f} W')
print(f'Rref bei 18V DC und kurzgeschlossenem DUT: {18**2/27:.2f} W; Abschaltung erforderlich.')
print(f'Gain={1+20000/1000:.1f}, {20*log10(21):.3f} dB; 8Vrms benoetigt ideal {8/21:.3f}Vrms am IC-Eingang.')
