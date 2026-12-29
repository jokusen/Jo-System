#!/usr/bin/env python3
"""Convert ONLY the restricted generated JoMeasure legacy dialect. Preserve sources.
No physical footprint or safety validation. Compare netlist to independent Netze.json.
"""
import argparse, json, pathlib, re, shlex, uuid

def q(s): return json.dumps(str(s),ensure_ascii=False)
def mm(n): return f'{int(n)*0.0254:.5f}'.rstrip('0').rstrip('.')
def uid(): return str(uuid.uuid4())
def prop(n,v,x,y,hide=False):
    return f'(property {q(n)} {q(v)} (at {mm(x)} {mm(y)} 0) (effects (font (size 1.27 1.27))'+(' (hide yes)' if hide else '')+'))'
def style(fill='N'): return '(stroke (width 0.254) (type default)) (fill (type '+{'N':'none','F':'outline','f':'background'}[fill]+'))'
def parse_lib(p):
    result={}
    for block in re.findall(r'^DEF .*?^ENDDEF',p.read_text(),re.M|re.S):
        lines=block.splitlines(); _,name,ref,*_=lines[0].split(); draw=[]; pins=[]; pinmap={}
        for line in lines[lines.index('DRAW')+1:lines.index('ENDDRAW')]:
            a=shlex.split(line); k=a[0]
            if k=='S':
                draw.append(f'(rectangle (start {mm(a[1])} {mm(a[2])}) (end {mm(a[3])} {mm(a[4])}) {style(a[-1])})')
            elif k=='P':
                pts=a[5:-1]; assert len(pts)==2*int(a[1]); draw.append('(polyline (pts '+' '.join(f'(xy {mm(x)} {mm(y)})' for x,y in zip(pts[::2],pts[1::2]))+') '+style(a[-1])+')')
            elif k=='T':
                # Generated libraries contain a polarity mark only; schematic pin names remain intact.
                assert a[7]=='+' or '+' in a, line
                draw.append(f'(text "+" (at {mm(a[2])} {mm(a[3])} 0) (effects (font (size 1.27 1.27))))')
            elif k=='X':
                _,pn,num,x,y,length,orient,_,_,_,_,typ,*extra=a; assert not extra
                angle={'R':0,'L':180,'U':90,'D':270}[orient]; et={'P':'passive','I':'input','O':'output','W':'power_in','w':'power_out'}[typ]
                pins.append(f'(pin {et} line (at {mm(x)} {mm(y)} {angle}) (length {mm(length)}) (name {q(pn)} (effects (font (size 1.016 1.016)))) (number {q(num)} (effects (font (size 1.016 1.016)))))'); pinmap[num]=(int(x),int(y))
            else: raise ValueError(line)
        result[name]=(ref,draw,pins,pinmap)
    return result

def convert(src,dst):
    sch=next(src.glob('PCB*.sch')); stem=sch.stem; raw=sch.read_text(); lib=next(src.glob('JoMeasure*.lib')); libname=lib.stem; syms=parse_lib(lib); root=uid(); objects=[]; local=[]; embedded=[]; actual={}; wiremap={}; labels={}; points={}; nc=set(); wires=[]
    dst.mkdir(parents=True,exist_ok=False)
    for name,(ref,draw,pins,_) in syms.items():
        body='(pin_names (offset 0.508)) (in_bom yes) (on_board yes) '+prop('Reference',ref,0,150)+prop('Value',name,0,-150)+f'(symbol {q(name+"_0_1")} '+''.join(draw)+')'+f'(symbol {q(name+"_1_1")} '+''.join(pins)+')'
        local.append(f'(symbol {q(name)} {body})'); embedded.append(f'(symbol {q(libname+":"+name)} {body})')
    for b in re.findall(r'^\$Comp\n.*?^\$EndComp',raw,re.M|re.S):
        lines=b.splitlines(); _,lid,ref=lines[1].split(); name=lid.split(':')[-1]; _,xs,ys=lines[3].split(); x,y=int(xs),int(ys); assert lines[-2].strip()=='1 0 0 -1'; vals=shlex.split(lines[5]); val=vals[2]; fx,fy=map(int,shlex.split(lines[4])[4:6]); vx,vy=map(int,vals[4:6]); symid=uid(); pinmap=syms[name][3]
        pins=''.join(f'(pin {q(n)} (uuid {uid()}))' for n in pinmap)
        objects.append(f'(symbol (lib_id {q(libname+":"+name)}) (at {mm(x)} {mm(y)} 0) (unit 1) (in_bom yes) (on_board yes) (dnp {"yes" if "DNP" in val.upper() else "no"}) (uuid {symid}) '+prop('Reference',ref,fx,fy)+prop('Value',val,vx,vy)+pins+f'(instances (project {q(stem)} (path "/{root}" (reference {q(ref)}) (unit 1)))))')
        actual[ref]={'value':val,'pins':{n:(x+px,y-py) for n,(px,py) in pinmap.items()}}
    for m in re.finditer(r'^Wire Wire Line\n\s*(-?\d+) (-?\d+) (-?\d+) (-?\d+)',raw,re.M):
        x,y,X,Y=map(int,m.groups()); wires.append(((x,y),(X,Y)))
    for m in re.finditer(r'^Text Label (\d+) (\d+) (\d+) [^\n]*\n([^\n]+)',raw,re.M):
        x,y,a=map(int,m.groups()[:3]); v=m[4]; assert a==0; labels.setdefault((x,y),set()).add(v);objects.append(f'(label {q(v)} (at {mm(x)} {mm(y)} 0) (effects (font (size 1.27 1.27)) (justify left bottom)) (uuid {uid()}))')
    for m in re.finditer(r'^NoConn ~ (\d+) (\d+)',raw,re.M):
        x,y=map(int,m.groups());nc.add((x,y));objects.append(f'(no_connect (at {mm(x)} {mm(y)}) (uuid {uid()}))')
    for m in re.finditer(r'^Text Notes (\d+) (\d+) (\d+) (\d+) [^\n]*\n([^\n]+)',raw,re.M):
        x,y,a,size=map(int,m.groups()[:4]); assert a==0;objects.append(f'(text {q(m[5])} (at {mm(x)} {mm(y)} 0) (effects (font (size {mm(size)} {mm(size)})) (justify left bottom)) (uuid {uid()}))')
    # Trim only excess tails beyond an attached label, with no component pin or other wire at the tail.
    pinpoints={p for v in actual.values() for p in v['pins'].values()}
    ends={p:sum(p in w for w in wires) for w in wires for p in w}
    def inside(p,a,b):return min(a[0],b[0])<=p[0]<=max(a[0],b[0]) and min(a[1],b[1])<=p[1]<=max(a[1],b[1])
    trimmed=[]
    for a,b in wires:
        lp=[p for p in labels if inside(p,a,b)]
        if a not in pinpoints and a not in labels and ends[a]==1 and lp:
            a=min(lp,key=lambda p:abs(p[0]-a[0])+abs(p[1]-a[1]))
        if b not in pinpoints and b not in labels and ends[b]==1 and lp:
            b=min(lp,key=lambda p:abs(p[0]-b[0])+abs(p[1]-b[1]))
        if a!=b:trimmed.append((a,b))
    wires=trimmed
    # Split wires at label anchors, preserving all electrical connections.
    for (x,y),(X,Y) in wires:
        assert x==X or y==Y
        pts={(x,y),(X,Y)} | {p for p in labels if min(x,X)<=p[0]<=max(x,X) and min(y,Y)<=p[1]<=max(y,Y)}
        pts=sorted(pts)
        for a,b in zip(pts,pts[1:]):
            wiremap.setdefault(a,set()).add(b); wiremap.setdefault(b,set()).add(a)
            objects.append(f'(wire (pts (xy {mm(a[0])} {mm(a[1])}) (xy {mm(b[0])} {mm(b[1])})) (stroke (width 0) (type default)) (uuid {uid()}))')
    # Resolve legacy wires by endpoint graph. Abort on multiple labels or unknown pins.
    for ref,info in actual.items():
        for n,p in info['pins'].items():
            seen=set();todo=[p];names=set()
            while todo:
                z=todo.pop()
                if z in seen:continue
                seen.add(z);names|=labels.get(z,set());todo.extend(wiremap.get(z,set())-seen)
            if p in nc: assert not names; v=None
            else: assert len(names)==1,(ref,n,p,names);v=next(iter(names))
            info['pins'][n]=v
    expected=src/'Netze.json'
    if expected.exists():
        e=json.loads(expected.read_text()); e={k:(v if 'pins' in v else {'pins':v}) for k,v in e.items() if isinstance(v,dict)};assert set(e)==set(actual),(set(e)-set(actual),set(actual)-set(e))
        for k,v in e.items():
            assert v.get('value',actual[k]['value'])==actual[k]['value'],(k,v,actual[k]);
            for n,p in v['pins'].items():
                assert p==actual[k]['pins'][n] or (p in ('NC','N/C','NO_CONNECT','OPEN') and actual[k]['pins'][n] is None),(k,n,p,actual[k]['pins'][n])
    paper=re.search(r'^\$Descr (A\d)',raw,re.M)[1];title=f'JoMeasure {stem} – Import-Arbeitskopie / NICHT ZUR FERTIGUNG'
    (dst/(stem+'.kicad_sch')).write_text(f'(kicad_sch (version 20250114) (generator "eeschema") (uuid {root}) (paper {q(paper)}) (title_block (title {q(title)})) (lib_symbols '+''.join(embedded)+')\n'+'\n'.join(objects)+f'\n(sheet_instances (path "/" (page "1"))))\n')
    (dst/(libname+'.kicad_sym')).write_text('(kicad_symbol_lib (version 20231120) (generator "kicad_symbol_editor") '+''.join(local)+')\n')
    (dst/'sym-lib-table').write_text(f'(sym_lib_table (version 7) (lib (name {q(libname)}) (type "KiCad") (uri {q("${KIPRJMOD}/"+libname+".kicad_sym")}) (options "") (descr "JoMeasure draft import")))\n')
    (dst/(stem+'.kicad_pro')).write_text('{}\n')
    (dst/'legacy_resolved.json').write_text(json.dumps(actual,indent=2,ensure_ascii=False));print(stem,len(actual),'components',sum(len(v['pins']) for v in actual.values()),'pins; independent JSON',expected.exists())
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('source',type=pathlib.Path);a.add_argument('destination',type=pathlib.Path);r=a.parse_args();convert(r.source,r.destination)
