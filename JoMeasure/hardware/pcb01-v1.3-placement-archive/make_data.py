from pathlib import Path
import json,csv,itertools,html
import argparse
parser = argparse.ArgumentParser(description="Reproduce historical PCB01 draft data in a new directory")
parser.add_argument("--output-dir", required=True, type=Path)
P = parser.parse_args().output_dir
P.mkdir(parents=True, exist_ok=False)
D={};S={}
def add(r,v,ns,fp,x,y,angle=0):
 D[r]=dict(value=v,pins={str(i):n for i,n in enumerate(ns,1)})
 S[r]=dict(footprint=fp,x=x,y=y,angle=angle)
term=lambda n:f'TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-{n}-5.08_1x{n:02}_P5.08mm_Horizontal'
head='Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical'
res='Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal'
big='Resistor_THT:R_Axial_DIN0614_L14.3mm_D5.7mm_P20.32mm_Horizontal'
dio='Diode_THT:D_DO-35_SOD27_P10.16mm_Horizontal'
for r,v,ns,x,y,a in [('J1','AMP_IN',['AMP_A','AGND'],10,91,0),('J2','DUT_OUT',['DUT_P','AGND'],29,91,0),('J3','MIC_LINE',['MIC_IN','AGND'],60,91,0),('J4','ADC_OUT',['ADC_R','ADC_L','AGND'],83,91,0),('J5','MODE_FR_Z',['AMP_A','SENSE_B','Z_FEED','ADC_L','MIC_S','SENSE_L'],37,7,180),('J6','MEAS_CAL',['SENSE_B','DUT_P'],43,91,0),('J7','RANGE',['AMP_A','R_10','R_21','R_44','SENSE_B','L_10','L_21','L_44'],102,7,180)]:add(r,v,ns,term(len(ns)),x,y,a)
for r,v,ns,x,y in [('J8','TP_A_GND',['AMP_A','AGND'],20,71),('J9','TP_B_GND',['SENSE_B','AGND'],34,71),('J10','TP_ADC',['ADC_R','ADC_L'],96,68)]:add(r,v,ns,head,x,y,90)
add('R1','27R 1% 10W',['Z_FEED','SENSE_B'],'Package_TO_SOT_THT:TO-220-2_Vertical',8,69,90)
for i,(val,ran) in enumerate([('4120R 0.1%','10'),('9090R 0.1%','21'),('19600R 0.1%','44')]):
 for off,side,x,out in [(0,'R',10,'ADC_R'),(4,'L',58,'SENSE_L')]:
  r='R'+str(2+i+off); rr='R'+str(12+i+(3 if side=='L' else 0)); mid=r+'_MID'
  add(r,val,[side+'_'+ran,mid],res,x,20+7*i)
  add(rr,val,[mid,out],res,x+20,20+7*i)
add('R5','910R 0.1%',['ADC_R','AGND'],res,30,42)
add('R9','910R 0.1%',['SENSE_L','AGND'],res,78,42)
add('R10','2k2 2W candidate',['MIC_IN','R10_MID'],big,43,70)
add('R18','2k2 2W candidate',['R10_MID','MIC_S'],big,43,80)
add('R11','1k 0.1% candidate',['MIC_S','AGND'],res,83,80)
for base,chan,x in [(20,'ADC_R',10),(30,'ADC_L',58)]:
 nodes=[(chan+'_D0_1',chan),(chan+'_D0_2',chan+'_D0_1'),('AGND',chan+'_D0_2'),(chan+'_D1_2','AGND'),(chan+'_D1_1',chan+'_D1_2'),(chan,chan+'_D1_1')]
 for i,ns in enumerate(nodes):add('D'+str(base+i),'BAV21 DNP',ns,dio,x+16*(i%3),49+8*(i//3))
assert len(D)==40 and sum(len(x['pins']) for x in D.values())==91 and set(S)==set(D)
(P/'netlist_v1_3.json').write_text(json.dumps(D,indent=2))
(P/'placement.json').write_text(json.dumps(S,indent=2))
# Conservative rectangles for physical planning only; not library courtyard or DRC.
rects=[]
for r,s in S.items():
 x,y=s['x'],s['y'];f=s['footprint'];a=s['angle']
 if r in ['J1','J2','J3','J4','J5','J6','J7']:
  n=len(D[r]['pins']); left,right=(-2.54,5.08*(n-1)+2.54);lo,hi=-5,5
 elif r in ['J8','J9','J10']:left,right=-1.5,1.5;lo,hi=-1.5,4.04
 elif r=='R1':left,right=-3.0,8.0;lo,hi=-3.0,3.0
 elif r in ['R10','R18']:left,right=-1.6,21.92;lo,hi=-3.4,3.4
 else:left,right=-1.2,11.36;lo,hi=-2,2
 def rotate(u,v):return (u,v) if a==0 else (-u,-v) if a==180 else (v,-u)
 pts=[rotate(u,v) for u,v in itertools.product((left,right),(lo,hi))];xs=[x+u for u,v in pts];ys=[y+v for u,v in pts]
 rects.append((r,min(xs),min(ys),max(xs),max(ys)))
# Mount holes as 6.4mm mechanical keepouts.
for i,(x,y) in enumerate([(4,4),(106,17),(4,96),(106,96)],1):rects.append(('H'+str(i),x-3.2,y-3.2,x+3.2,y+3.2))
errors=[]
for i,(r,x,y,X,Y) in enumerate(rects):
 if x<0 or y<0 or X>110 or Y>100:errors.append(('edge',r))
 for q,a,b,A,B in rects[i+1:]:
  if min(X,A)>max(x,a) and min(Y,B)>max(y,b):errors.append(('overlap',r,q))
print('Mechanical envelope overlaps:',errors)
(P/'placement_checks.json').write_text(json.dumps(dict(components=len(D),pads=sum(len(d['pins']) for d in D.values()),net_count=len({n for d in D.values() for n in d['pins'].values()}),DNP=12,estimated_envelope_conflicts=errors,dimensions_mm=[110,100],status='NO_GO: no KiCad generation or DRC performed locally'),indent=2))
svg=['<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="1060" viewBox="-4 -5 118 114">','<rect x="-4" y="-5" width="118" height="114" fill="#fff"/>','<rect x="0" y="0" width="110" height="100" rx="1" fill="#e6f0ec" stroke="#28493b" stroke-width=".45"/>']
for r,x,y,X,Y in rects:
 color='#d7dce2' if r.startswith('H') else '#c2d6e8' if r.startswith('J') else '#f7dfb4' if r.startswith('D') else '#e4e6d4'
 if r.startswith('H'):svg.append(f'<circle cx="{(x+X)/2}" cy="{(y+Y)/2}" r="1.6" fill="white" stroke="#52616a" stroke-width=".2"/>');continue
 svg.append(f'<rect x="{x}" y="{y}" width="{X-x}" height="{Y-y}" rx=".35" fill="{color}" stroke="#52616a" stroke-width=".2"/>')
 svg.append(f'<text x="{(x+X)/2}" y="{(y+Y)/2+.6}" text-anchor="middle" font-size="1.65" font-family="sans-serif" fill="#182a32">{r}</text>')
for t,x,y in [('R-Kanal',25,16),('L-Kanal',76,16),('Schutzdioden – DNP',55,45.8),('R1: Kühlung',13,78),('Mikrofon-Pad',55,86),('PCB01 · Platzierung ohne Leiterbahnen · 110 × 100 mm · ENTWURF',55,104.2)]:
 svg.append(f'<text x="{x}" y="{y}" font-size="1.7" text-anchor="middle" font-family="sans-serif" fill="#203b32">{html.escape(t)}</text>')
(P/'Platzierung.svg').write_text(''.join(svg+['</svg>']))
with (P/'Bauteile.csv').open('w',newline='',encoding='utf-8-sig') as f:
 w=csv.writer(f,delimiter=';');w.writerow(['Ref','Wert','Footprint-Kandidat','Bestueckung','Status']);w.writerows([r,D[r]['value'],S[r]['footprint'],'DNP' if r.startswith('D') else 'Entwurf','Keine Bestell-/Fertigungsfreigabe'] for r in D)
