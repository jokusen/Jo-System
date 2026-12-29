#!/usr/bin/env python3
"""JoMeasure PCB01 placement prototype. Requires KiCad 9 pcbnew and stock footprints.
No routing; NO_GO fabrication. Builds into this directory, not an installed project.
"""
from pathlib import Path
import json, csv, argparse
P = Path(__file__).resolve().parent
D = json.loads((P/'netlist_v1_3.json').read_text())
S = json.loads((P/'placement.json').read_text())
W,H = 110,100
O=(20,20)
assert set(D)==set(S)

def main():
    p=argparse.ArgumentParser();p.add_argument('--library', default='/usr/share/kicad/footprints');p.add_argument('--output',default=str(P/'PCB01_DRAFT.kicad_pcb'));a=p.parse_args()
    import pcbnew as k
    lib=Path(a.library); out=Path(a.output)
    if out.exists():raise FileExistsError(out)
    b=k.BOARD(); b.SetCopperLayerCount(2)
    mm=k.FromMM
    def pt(x,y):return k.VECTOR2I(mm(x),mm(y))
    def xy(x,y):return pt(x+O[0],y+O[1])
    nets={}
    for name in sorted({n for d in D.values() for n in d['pins'].values()}):
        n=k.NETINFO_ITEM(b,'/'+name);b.Add(n);nets[name]=n
    for ref,info in S.items():
        folder,name=info['footprint'].split(':'); f=k.FootprintLoad(str(lib/(folder+'.pretty')),name)
        if not f:raise RuntimeError('Missing footprint: '+info['footprint'])
        f.SetReference(ref);f.SetValue(D[ref]['value']);f.SetFPID(k.LIB_ID(folder,name));f.SetOrientationDegrees(info['angle']);f.SetPosition(xy(info['x'],info['y']));f.Value().SetVisible(False)
        b.Add(f)
        assert {pad.GetNumber() for pad in f.Pads()}==set(D[ref]['pins']),(ref,info)
        for pad in f.Pads():pad.SetNet(nets[D[ref]['pins'][pad.GetNumber()]])
    for i,(x,y) in enumerate([(4,4),(106,17),(4,96),(106,96)],1):
        f=k.FootprintLoad(str(lib/'MountingHole.pretty'),'MountingHole_3.2mm_M3'); assert f
        f.SetReference('H'+str(i));f.SetValue('M3');f.SetPosition(xy(x,y));f.SetFPID(k.LIB_ID('MountingHole','MountingHole_3.2mm_M3'));f.Value().SetVisible(False);b.Add(f)
    for start,end in [((0,0),(W,0)),((W,0),(W,H)),((W,H),(0,H)),((0,H),(0,0))]:
        sh=k.PCB_SHAPE(b);sh.SetShape(k.SHAPE_T_SEGMENT);sh.SetStart(xy(*start));sh.SetEnd(xy(*end));sh.SetLayer(k.Edge_Cuts);sh.SetWidth(mm(.05));b.Add(sh)
    for t,x,y in [('JoMeasure PCB01 - PLACEMENT DRAFT',55,15),('HEATSINK R1',13,72),('DNP CLAMPS - NO ESI',90,62)]:
        s=k.PCB_TEXT(b);s.SetText(t);s.SetPosition(xy(x,y));s.SetTextSize(pt(1,1));s.SetTextThickness(mm(.15));s.SetLayer(k.F_SilkS);b.Add(s)
    k.SaveBoard(str(out),b)
    re=k.LoadBoard(str(out));got={(f.GetReference(),pad.GetNumber()):pad.GetNetname().lstrip('/') for f in re.GetFootprints() if f.GetReference() in D for pad in f.Pads()}
    expected={(r,p):n for r,d in D.items() for p,n in d['pins'].items()}
    assert got==expected
    print('Placement saved',out,'pads',len(got),'UNROUTED, NO_GO')
if __name__=='__main__':main()
