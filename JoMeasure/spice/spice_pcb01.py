"""Partial, linear ngspice model of PCB01 in Z mode. No protection or IC model."""
from .shared import Spice, require, output_path, write_report

def run(spice,rt,zr,zl,load):
    lines=['JoMeasure PCB01 ideal Z mode','V1 a 0 AC 1','Rref a b 27',f'RtopR a ar {rt}',f'RtopL b al {rt}','RbotR ar 0 910','RbotL al 0 910',f'RinR ar 0 {zr}',f'RinL al 0 {zl}']
    if load:lines += [f'Rdut b 0 {load}']
    spice.run(lines[0],lines[1:],"ac dec 10 10 40000")
    left=spice.vector('v(al)',complex_values=True)
    right=spice.vector('v(ar)',complex_values=True)
    require(len(left)==len(right)>30,"invalid PCB01 vector lengths")
    require(all(v!=0 for v in right),"zero reference voltage")
    return [l/r for l,r in zip(left,right)],len(right)
def main():
    dest=output_path(__doc__)
    spice=Spice()
    out=[]
    for rt in (8200,18000,39000):
        for zr,zl in ((5000,5000),(10000,10000),(47000,47000),(5000,47000),(47000,5000)):
            cal,n=run(spice,rt,zr,zl,None)
            for load in (4,8,16,27,100):
                z,n=run(spice,rt,zr,zl,load)
                require(len(z)==len(cal) and all(y!=0 and x/y!=1 for x,y in zip(z,cal)),"invalid calibration ratio")
                est=[27*(x/y)/(1-x/y) for x,y in zip(z,cal)]
                # Open calibration compensates channel scaling and the B divider; remaining loading is calculable.
                # Effective B load includes the entire divider plus ADC input.
                rb=rt+1/(1/910+1/zl)
                # Formula after open calibration: Z_est = Z_dut*(1+27/Rb), independent of nominal divider mismatch.
                expected=load*(1+27/rb)
                require(all(abs(v-expected)<1e-6 for v in est),(rt,zr,zl,load,est[0],expected))
                out.append(dict(series_ohm=rt,adc_r_ohm=zr,adc_l_ohm=zl,dut_ohm=load,points=n,z_measured_ohm=est[0].real,error_pct=100*(est[0].real/load-1)))
    write_report(dest,{'model':'ideal linear resistor network, open-calibrated, no parasitic capacitance or protection, no real ADC or amp','engine':'libngspice.so.0','load_cases':len(out),'open_calibrations':15,'ac_points_per_run':out[0]['points'],'results':out})
    for rt in (8200,18000,39000):
        rows=[r for r in out if r['series_ohm']==rt]
        print(rt,'cases',len(rows),'max residual %',max(abs(r['error_pct']) for r in rows))
    print('PASS',len(out),'load cases + 15 open calibration cases')

if __name__=="__main__":main()
