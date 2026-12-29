#!/usr/bin/env python3
"""Linear resistive model only. No diode, parasitic, thermal or transient simulation."""
import math, json, pathlib
from collections import defaultdict
P=pathlib.Path(__file__).parent
N=json.loads((P/'Netze.json').read_text())

def graph(mode,cal,rng):
    g=defaultdict(set)
    def join(a,b):g[a].add(b);g[b].add(a)
    def pin(j,i):return N[j]['pins'][str(i)]
    for a,b in ([(1,2),(4,5)] if mode=='FR' else [(1,3),(4,6)]):join(pin('J5',a),pin('J5',b))
    if not cal:join(pin('J6',1),pin('J6',2))
    for a,b in [(1,2+rng),(5,6+rng)]:join(pin('J7',a),pin('J7',b))
    return g

def same(g,a,b):
    seen={a};todo=[a]
    while todo:
        for n in g[todo.pop()]-seen:seen.add(n);todo.append(n)
    return b in seen

checks=0
for mode in ('FR','Z'):
 for cal in (False,True):
  for rng in range(3):
   g=graph(mode,cal,rng)
   assert same(g,'AMP_A','SENSE_B')==(mode=='FR')
   assert same(g,'AMP_A','Z_FEED')==(mode=='Z')
   assert same(g,'ADC_L','MIC_S')==(mode=='FR')
   assert same(g,'ADC_L','SENSE_L')==(mode=='Z')
   assert same(g,'DUT_P','SENSE_B')== (not cal)
   assert not same(g,'ADC_L','ADC_R')
   for k,r in enumerate(('10','21','44')):
    assert same(g,'AMP_A','R_'+r)==(rng==k)
    assert same(g,'SENSE_B','L_'+r)==(rng==k)
   checks+=1
print(f'Schaltmatrix: {checks}/12 Kombinationen OK (ideale Kontakte; keine ERC)')
print('Bereich | Vout bei 8 Vrms unbelastet | bei 10k Eingang | bei 25V DC Fehler unbelastet')
for rt in (8200,18000,39000):
 a=910/(rt+910);rp=1/(1/910+1/10000);b=rp/(rt+rp)
 print(f'{rt:5} R | {8*a:.4f} Vrms | {8*b:.4f} Vrms | {25*a:.4f} V DC')
# intentionally unequal input resistances and 0.1% divider variation
print('\nImpedanzmodell: Z, berechnet nach offener Kalibrierung, analytisch lastkorrigiert')
count=0
for rt in (8200,18000,39000):
 rr,rl=rt*1.001,rt*.999
 pr=1/(1/(910*.999)+1/10000);pl=1/(1/(910*1.001)+1/12000)
 kr=pr/(rr+pr);kl=pl/(rl+pl);load=rl+pl;ref=27.0
 def ratio(z):return kl/kr/(1+ref/load+(0 if z is None else ref/z))
 for z in (1,4,8,16,27,100,1000):
  q=ratio(z)/ratio(None);naive=ref*q/(1-q);corrected=naive/(1+ref/load)
  assert abs(corrected/z-1)<1e-10
  print(f'{rt:5} | {z:7.1f} ohm | {naive:10.4f} | {corrected:10.4f}')
  count+=1
print(f'{count}/21 analytische Plausibilitaetsfaelle OK; kein Nachweis fuer reale LIMP-Genauigkeit.')
print(f'Rref Kurzschluss bei 8 Vrms: {8**2/27:.3f} W; bei 25 V DC: {25**2/27:.3f} W (Fehlerfall nicht dauerfest).')
