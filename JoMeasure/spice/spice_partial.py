"""Partial passive/ideal controlled-source models. Not IC macro models or safety tests."""
import math, json
from .shared import Spice, require, output_path, write_report

def run(spice,title,lines,analysis,names,ac=False):
    spice.run(title,lines,analysis)
    out=[spice.vector(name,complex_values=ac) for name in names]
    require(len({len(v) for v in out})==1,(title,"vector length mismatch"))
    return out

def point(f,values,at):return values[min(range(len(f)),key=lambda i:abs(f[i]-at))]
def main():
    dest=output_path(__doc__)
    spice=Spice()
    results={}
    r02=[]
    for z in (5000,10000,47000,100000):
     for pad in (False,True):
        lines=['Vmic src 0 AC 1','Rsource src mic 100','Rphantom mic 0 6810','Cinput mic acp 47u','Rseries acp inp 47','Rbias inp 0 2200','Epre pre 0 inp 0 1','Cout pre acout 47u','Rbleed acout 0 100k','Rdirect acout direct 100','Rpad acout pad 9100','Rlower pad 0 1000',f'Rcontact {"pad" if pad else "direct"} micline 0.001','Rbleed2 micline 0 100k','Rpcb01 micline adc 820',f'Rin adc 0 {z}']
        f,y=run(spice,'PCB02 linear half-circuit',lines,'ac dec 100 20 40000',['frequency','v(adc)'],True);f=[v.real for v in f]
        v=point(f,y,20)/point(f,y,1000);db=20*math.log10(abs(v));require(abs(db)<.1,'abs(db)<.1')
        r02.append({'input_ohm':z,'pad':pad,'20Hz_relative_db':db,'phase_deg':math.degrees(math.atan2(v.imag,v.real))})
    results['PCB02']={'scope':'ideal gain=1, linear input/output RC; no INA217 model or P48 fault','cases':r02}
    r03=[]
    for rs in (.001,2500):
        lines=['Vsig src 0 AC 1',f'Rsource src mute {rs}','Rbleed mute 0 1meg','Cin mute plus 10u','Rbias plus 0 22k','Eamp out 0 plus minus 1meg','Rfb out minus 20k','Rg minus fb 1k','Cfb fb 0 220u','Rz out zob 1','Cz zob 0 220n','Rload out 0 8']
        f,y=run(spice,'PCB03 ideal amplifier RC',lines,'ac dec 100 10 40000',['frequency','v(out)'],True);f=[v.real for v in f]
        v=point(f,y,20)/point(f,y,1000);db=20*math.log10(abs(v));require(abs(db)<.1,'abs(db)<.1')
        r03.append({'source_ohm':rs,'20Hz_relative_db':db,'phase_deg':math.degrees(math.atan2(v.imag,v.real))})
    results['PCB03']={'scope':'ideal linear VCVS, no LM1875 bandwidth/SOA/stability model','cases':r03}
    t,vraw,vf=run(spice,'PCB04 simplified P48 discharge',['Rdis raw 0 4700','Rfilter raw filt 47','Craw raw 0 22u IC=48','Cfilt filt 0 47u IC=48'],'tran 1m 5 uic',['time','v(raw)','v(filt)'])
    cross=next(t[i] for i in range(len(t)) if max(abs(vraw[i]),abs(vf[i]))<1)
    require(1<cross<2,'1<cross<2')
    results['PCB04']={'scope':'only 22u/47u filter capacitors; no microphone, input coupling caps, regulator or fault model','both_filter_caps_below_1V_s':cross}
    lines=['Vref ref 0 2.5','Vsig sig 0 PULSE(0 18 1m 1u 1u 2 4) AC 1','R17 sig f1 100k','R18 f1 ref 10k','C1 f1 0 10u','R19 f1 out 100k','C2 out 0 1u']
    t,v=run(spice,'PCB05 DC filter step',lines,'tran 0.1m 0.4',['time','v(out)'])
    initial=2.5*100/110
    trip=next(t[i]-.001 for i in range(len(t)) if v[i]>=initial+.8/11)
    require(.02<trip<.05,'.02<trip<.05')
    f,y=run(spice,'PCB05 DC filter AC',lines,'ac dec 100 10 50',['frequency','v(out)'],True);res=abs(y[0])*11*12
    require(res<.8,'res<.8')
    results['PCB05']={'scope':'passive sense filter, ideal 2.5V reference; no comparator, relay or supervisor','18V_step_to_threshold_ms':trip*1000,'10Hz_12Vpeak_residual_V_input_referred':res}
    write_report(dest,results)
    for name,r in results.items():print(name,json.dumps(r))
    print('PARTIAL_SPICE_PASS')

if __name__=="__main__":main()
