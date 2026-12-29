"""Abstract requirements model, not firmware, not SPICE or hardware proof."""
from pathlib import Path
import json, itertools, math, cmath
from dataclasses import dataclass
P=Path(__file__).parent
D=json.loads((P/'Netze.json').read_text())
def pins(x): return list(x.get('pins',x).values())
def prior(n,ver,ref):
 return pins(json.loads((P/'Referenzen'/f'PCB{n}_V{ver}.json').read_text())[ref])
links=[('J1','04','0_1','J11'),('J2','04','0_1','J10'),('J3','03','0_1','J3'),('J4','03','0_1','J4'),('J5','02','0_1','J6'),('J6','04','0_1','J6'),('J7','03','0_1','J7'),('J8','01','0_2','J4')]
for j,n,v,r in links: assert pins(D[j])==prior(n,v,r),(j,pins(D[j]),prior(n,v,r))
print(f'Anschlussvergleich: {len(links)}/{len(links)} bestanden (Netznamen, keine physischen Pins).')
for k,expected in {'K1':['AMP_I',None,'AMP_A'],'K2':['MUTE_OUT','AGND','LEVEL_WIPER'],'K3':['MIC_LINE','AGND','LEVEL'],'K4':['P48_RAW','P48_DIS','P48_SRC'],'K5':['ESI_R','ADC_SAFE_R','ADC_R','ESI_L','ADC_SAFE_L','ADC_L']}.items(): assert pins(D[k])[2:]==expected
print('Relais-Kontaktmatrix: 5/5 funktionale Zuordnungen bestanden.')
@dataclass(frozen=True)
class Inputs:
 power:bool=True; rails:bool=True; dc:bool=True; peak:bool=True; current:bool=True; temp:bool=True; stop:bool=True; lock:bool=True; adc:bool=True; feedback:bool=True
 def good(self):return all(vars(self).values())
# States OFF, SAFE, PREP (phantom settle), CONNECT (power/ADC contacts settle), RUN, FAULT.
# Contact feedback is state-dependent, represented by good boolean only. Timer, interlock, ADC qualification are prerequisites, not implemented.
def step(state,i,arm=False,reset=False,settled=False,p48_changed=False,p48_ok=True,timeout=False):
 if not i.power:return 'OFF'
 if not i.good() or timeout:return 'FAULT'
 if state=='OFF':return 'SAFE'
 if state=='FAULT':return 'SAFE' if reset and not arm else 'FAULT'
 if p48_changed:return 'SAFE'
 if state=='SAFE':return 'PREP' if arm else 'SAFE'
 if state=='PREP':return 'CONNECT' if settled and p48_ok else 'PREP'
 if not p48_ok:return 'FAULT'
 if state=='CONNECT':return 'RUN' if settled else 'CONNECT'
 return state
# no outputs in SAFE/FAULT/OFF. PREP may enable P48. CONNECT powers K1/K5 before signal unmute.
def out(state,i,p48=False):
 if not i.good() or state in ('OFF','SAFE','FAULT'):return (False,)*6
 return (state in ('CONNECT','RUN'),state=='RUN',state=='RUN',p48,state in ('CONNECT','RUN'),True)
count=0
for vals in itertools.product([False,True],repeat=10):
 i=Inputs(*vals)
 for st in ('OFF','SAFE','PREP','CONNECT','RUN','FAULT'):
  o=out(st,i,True)
  if not i.good():assert not any(o)
  if not i.good():assert step(st,i,arm=True) in ('OFF','FAULT')
  if o[1] or o[2]:assert o[0] and o[4] and o[5]
  count+=1
print(f'Abstrakte Zustands-/Fehlerkombinationen: {count} geprüft.')
i=Inputs();st='OFF'
for args,expected in [({},'SAFE'),({'arm':True},'PREP'),({'settled':True,'p48_ok':False},'PREP'),({'settled':True},'CONNECT'),({'settled':True},'RUN'),({'p48_changed':True},'SAFE'),({},'SAFE')]:
 st=step(st,i,**args);assert st==expected
assert step('RUN',Inputs(dc=False))=='FAULT';assert step('FAULT',i,arm=True)=='FAULT';assert step('FAULT',i,reset=True)=='SAFE';assert step('RUN',Inputs(power=False))=='OFF';assert step('PREP',i,timeout=True)=='FAULT'
print('Sequenz, Timeout, manuelle Wiederfreigabe, Stromausfall: bestanden (abstrakt).')
# Bias network V=(10k*Vsig+Rin*2.5)/(Rin+10k)
def sense(v,r=100000):return (10000*v+r*2.5)/(r+10000)
for name,lo,hi,r in [('BUS24',21.6,26.4,100000),('VP18',17.1,18.9,100000),('VN18',-18.9,-17.1,100000),('VP15',14.55,15.45,100000),('VN15',-15.45,-14.55,100000),('P48_RAW',44,52,220000),('AMP_FAST',-12,12,100000),('AMP_DC',-.8,.8,100000)]:
 print(f'{name:12s}: Signal {lo:6.2f} .. {hi:6.2f} V -> Komparator {sense(lo,r):.4f} .. {sense(hi,r):.4f} V (ideal)')
# Two-pole passive ladder; Thevenin R of input divider, assumes ideal reference.
r1=100000*10000/110000;r2=100000;c1=10e-6;c2=1e-6
a=r1*c1+r1*c2+r2*c2;b=r1*r2*c1*c2
for f in [10,20,50]:
 s=2j*math.pi*f;h=1/(1+a*s+b*s*s);print(f'DC-Filter: {f} Hz, 12Vpeak -> {12*abs(h):.3f} V eingangsbezogen, ideal')
# illustrative step threshold time (zero initial signal).
t1=(a+math.sqrt(a*a-4*b))/2;t2=(a-math.sqrt(a*a-4*b))/2
for v in [1,5,18]:
 t=0
 while v*(1-(t1*math.exp(-t/t1)-t2*math.exp(-t/t2))/(t1-t2))<.8:t+=.0001
 print(f'DC-Sprung {v} V: 0.8V Schwelle nach {t*1000:.1f} ms, OHNE Relais/Logik')
print('Keine KiCad/ERC-, SPICE-, Hardware- oder Sicherheitsabnahme.')
