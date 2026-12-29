from pathlib import Path
import json, math, itertools
p=Path(__file__).parent
n=json.loads((p/'Netze.json').read_text()); pins=lambda r:n[r]['pins']
checks=[('LM350 pos',pins('U1')=={'1':'ADJ_P','2':'VP18','3':'BUS24'}),('LM350 neg',pins('U2')=={'1':'ADJ_N','2':'AGND','3':'ISO_P'}),('isolated return',pins('J3')['4']=='VN18' and pins('J3')['2']=='PGND'),('positive feedback',pins('R1')=={'1':'VP18','2':'ADJ_P'} and pins('R2')=={'1':'ADJ_P','2':'AGND'}),('negative feedback',pins('R3')=={'1':'AGND','2':'ADJ_N'} and pins('R4')=={'1':'ADJ_N','2':'VN18'}),('P48 default NC discharge',pins('J6')=={'1':'P48_RAW','2':'P48_DIS','3':'P48_SRC'} and pins('R7')=={'1':'P48_DIS','2':'AGND'}),('negative electrolytics',pins('C8')=={'1':'AGND','2':'VN18'} and pins('C15')=={'1':'AGND','2':'VN15'}),('star link',pins('J4')=={'1':'PGND','2':'AGND'})]
for label,ok in checks: assert ok,label;print('PASS',label)
for folder,ref,local in [('JoMeasure_PCB02_V0_1','J1','J9'),('JoMeasure_PCB03_V0_1','J6','J8')]:
 f=p.parent/folder/'Netze.json'
 if f.exists():
  old=json.loads(f.read_text())[ref]; assert old.get('pins',old)==pins(local);print('PASS Schnittstelle',folder,ref,local)
 else:print('SKIP Schnittstelle',folder)
print('\nIdeal calculations only; no ERC, SPICE or hardware.')
v=1.25*(1+1600/120)+50e-6*1600
print(f'LM350 nominal {v:.4f}V; at nominal 24V heat:')
for i in [.1,.5,1,1.5,1.6]:
 pd=(24-v)*i;print(f'I={i:.1f}A P={pd:.2f}W, Tj model at 40C, 6.5K/W={40+pd*6.5:.1f}C')
print('Worst positive 25.2V / 1.6A nominal setpoint:',round((25.2-v)*1.6,2),'W')
# nominal plus margin for control and phantom; conversion efficiency assumed
pin=24*1.6+24*1.6/.85+6/.85+1.2/.8+3
print(f'Conservative nominal input budget {pin:.2f}W, {pin/24:.2f}A; not a peak/inrush guarantee')
print(f'Preamp filter at 100mA: drop={2.2*.1:.2f}V; RC corner={1/(2*math.pi*2.2*100e-6):.1f}Hz')
print(f'P48 both pins short (feed resistors only): {2*48/6810*1000:.2f}mA, each resistor {48**2/6810:.3f}W')
print(f'P48 R7 peak {48**2/4700:.3f}W; ideal 69uF decay 48->1V: {4700*69e-6*math.log(48):.3f}s')
print('PCB02 input caps and 4700u rail caps NOT modeled; no discharge/safety claim.')
