from __future__ import annotations

from dataclasses import dataclass
import json, math, os, struct, stat
from typing import Iterable

MAX_SCAN_BYTES = 64 * 1024 * 1024
MAX_VERTICES = 1_000_000


def _check_points(points):
    if any(not math.isfinite(v) for p in points for v in p):
        raise ValueError('Scan contains non-finite coordinates.')
    return points


@dataclass(slots=True)
class ScanData:
    source: str
    format: str
    points: list[tuple[float,float,float]]
    objects: list[dict]
    width: float
    depth: float
    height: float
    note: str = ""


def _sample(points: list[tuple[float,float,float]], max_points: int = 50000) -> list[tuple[float,float,float]]:
    if len(points) <= max_points:
        return points
    if max_points < 2:
        return points[:max(0,max_points)]
    # Evenly spaced indices over the entire input, including both endpoints.
    indices = {i * (len(points)-1) // (max_points-1) for i in range(max_points)}
    if max_points >= 8:
        # Keep each coordinate extremum as well as both endpoints so the
        # normalized room bounds do not silently shrink during sampling.
        required = {0, len(points)-1}
        for axis in range(3):
            required.add(min(range(len(points)), key=lambda i: points[i][axis]))
            required.add(max(range(len(points)), key=lambda i: points[i][axis]))
        missing = required - indices
        removable = sorted(indices - required)[:len(missing)]
        indices.difference_update(removable)
        indices.update(missing)
    return [points[i] for i in sorted(indices)]


def _read_obj(path: str) -> list[tuple[float,float,float]]:
    pts=[]
    with open(path,'r',encoding='utf-8-sig') as f:
        for line_number,line in enumerate(f,1):
            # OBJ separates records with whitespace, not just a literal space.
            p=line.partition('#')[0].split()
            if not p or p[0]!='v':
                continue
            if len(p)<4:
                raise ValueError(f'Incomplete OBJ vertex at line {line_number}.')
            if len(pts)>=MAX_VERTICES:
                raise ValueError('Excessive OBJ vertex count.')
            try:
                pts.append((float(p[1]),float(p[2]),float(p[3])))
            except ValueError as exc:
                raise ValueError(f'Invalid OBJ vertex at line {line_number}.') from exc
    if not pts: raise ValueError('OBJ enthält keine lesbaren Vertices.')
    return _sample(_check_points(pts))


def _read_ply(path: str) -> list[tuple[float,float,float]]:
    with open(path,'rb') as f:
        header=[]
        while True:
            line=f.readline()
            if not line: raise ValueError('Ungültige PLY-Datei.')
            s=line.decode('ascii','replace').strip(); header.append(s)
            if s=='end_header': break
        if header[0] != 'ply': raise ValueError('Invalid PLY signature.')
        fmt=None; count=0; props=[]; in_vertex=False; first_element=True
        for s in header:
            if s.startswith('format '): fmt=s.split()[1]
            elif s.startswith('element vertex '):
                if not first_element: raise ValueError('Vertex element must appear first and once.')
                count=int(s.split()[2]); in_vertex=True; props=[]; first_element=False
                if not 1 <= count <= MAX_VERTICES: raise ValueError('Invalid or excessive PLY vertex count.')
            elif s.startswith('element '):
                first_element=False; in_vertex=False
            elif in_vertex and s.startswith('property '):
                p=s.split()
                if len(p)!=3 or p[1]=='list': raise ValueError('Unsupported PLY vertex property.')
                props.append((p[1],p[2]))
        names=[n for _,n in props]
        try: xi,yi,zi=names.index('x'),names.index('y'),names.index('z')
        except ValueError: raise ValueError('PLY benötigt x/y/z-Vertex-Eigenschaften.')
        pts=[]
        if fmt=='ascii':
            for _ in range(count):
                p=f.readline().decode('ascii','replace').split()
                if len(p)!=len(props): raise ValueError('Truncated or malformed PLY vertex.')
                pts.append((float(p[xi]),float(p[yi]),float(p[zi])))
        else:
            endian='<' if fmt=='binary_little_endian' else '>' if fmt=='binary_big_endian' else None
            if not endian: raise ValueError(f'PLY-Format {fmt} wird nicht unterstützt.')
            fm={'char':'b','int8':'b','uchar':'B','uint8':'B','short':'h','int16':'h','ushort':'H','uint16':'H','int':'i','int32':'i','uint':'I','uint32':'I','float':'f','float32':'f','double':'d','float64':'d'}
            try: sfmt=endian+''.join(fm[t] for t,_ in props)
            except KeyError as e: raise ValueError(f'PLY-Propertytyp {e.args[0]} wird nicht unterstützt.')
            size=struct.calcsize(sfmt)
            for _ in range(count):
                b=f.read(size)
                if len(b)!=size: raise ValueError('Truncated binary PLY vertex.')
                vals=struct.unpack(sfmt,b); pts.append((float(vals[xi]),float(vals[yi]),float(vals[zi])))
        if not pts: raise ValueError('PLY enthält keine lesbaren Punkte.')
        return _sample(_check_points(pts))


def _vec3(v, default=(0.0,0.0,0.0)):
    if isinstance(v,(list,tuple)) and len(v)>=3: return tuple(float(x) for x in v[:3])
    if isinstance(v,dict):
        if all(k in v for k in ('x','y','z')): return (float(v['x']),float(v['y']),float(v['z']))
        vals=list(v.values())
        if len(vals)>=3:
            try:return tuple(float(x) for x in vals[:3])
            except Exception: pass
    return default


def _nested_transform_is_row_major(t):
    # Both conventions can express zero translation; prefer Apple column
    # layout unless only the final column carries a translation.
    column_translation = (float(t[3][0]),float(t[3][1]),float(t[3][2]))
    row_translation = (float(t[0][3]),float(t[1][3]),float(t[2][3]))
    return not any(abs(x)>1e-9 for x in column_translation) and any(abs(x)>1e-9 for x in row_translation)


def _transform_translation(t):
    # Apple SIMD Codable exports vary between examples/tools. Accept common flat/matrix/column forms.
    if isinstance(t,(list,tuple)):
        if len(t)==16: return (float(t[12]),float(t[13]),float(t[14]))
        if len(t)==4 and all(isinstance(r,(list,tuple)) and len(r)>=4 for r in t):
            # Prefer column-major translation, fall back row-major if needed.
            c=(float(t[3][0]),float(t[3][1]),float(t[3][2]))
            r=(float(t[0][3]),float(t[1][3]),float(t[2][3]))
            return r if _nested_transform_is_row_major(t) else c
    if isinstance(t,dict):
        cols=t.get('columns')
        if isinstance(cols,(list,tuple)) and len(cols)>=4: return _vec3(cols[3])
        if all(k in t for k in ('x','y','z')): return _vec3(t)
    return (0.0,0.0,0.0)


def _transform_yaw_deg(t):
    try:
        if isinstance(t,(list,tuple)):
            if len(t)==16:
                # World X basis projected to X/Z. RoomPlan maps world Z to JoLight +Y.
                return math.degrees(math.atan2(float(t[2]),float(t[0])))
            if len(t)==4 and all(isinstance(r,(list,tuple)) and len(r)>=4 for r in t):
                z_basis = t[2][0] if _nested_transform_is_row_major(t) else t[0][2]
                return math.degrees(math.atan2(float(z_basis),float(t[0][0])))
        if isinstance(t,dict) and isinstance(t.get('columns'),(list,tuple)) and len(t['columns'])>=1:
            c=t['columns'][0]; v=_vec3(c,(1,0,0)); return math.degrees(math.atan2(v[2],v[0]))
    except Exception:
        pass
    return 0.0

def _category_name(item, fallback='Objekt'):
    c=item.get('category',fallback) if isinstance(item,dict) else fallback
    if isinstance(c,str): return c
    if isinstance(c,dict):
        for k in ('rawValue','category','name','value'):
            if k in c:return str(c[k])
    return str(c)


def _read_roomplan(path: str) -> ScanData:
    with open(path,'r',encoding='utf-8') as f: raw=json.load(f)
    # Apple sample exports can wrap the room/structure.
    data=raw.get('room',raw.get('capturedRoom',raw)) if isinstance(raw,dict) else raw
    if not isinstance(data,dict):
        raise ValueError('Invalid RoomPlan room object.')
    def geometry(key):
        rows=data.get(key,[])
        if not isinstance(rows,list) or any(not isinstance(item,dict) for item in rows):
            raise ValueError(f'Invalid RoomPlan geometry: {key}.')
        return rows
    walls,objs,doors,windows=(geometry(key) for key in ('walls','objects','doors','windows'))
    if not (walls or objs or doors or windows): raise ValueError('JSON sieht nicht wie ein Apple-RoomPlan-Export aus.')
    boxes=[]; pts=[]
    def add_box(item, typ, group, blocking=True):
        dim=_vec3(item.get('dimensions',(1,.1,1)))
        pos=_transform_translation(item.get('transform'))
        _check_points([dim,pos])
        # RoomPlan uses Y as vertical. Map world X->JoLight X, world Z->JoLight Y, world Y->JoLight Z.
        width=max(.02,abs(dim[0])); height=max(.02,abs(dim[1])); depth=max(.02,abs(dim[2]))
        x,y,z=pos[0],pos[2],pos[1]-height/2
        box={'id':'','name':_category_name(item,typ).replace('_',' ').title(),'type':typ,'x':x,'y':y,'z':z,
             'width':width,'depth':depth,'height':height,'rotation_deg':_transform_yaw_deg(item.get('transform')),'color':'#6d7480','group':group,
             'beam_blocking':blocking,'light_behavior':'obstacle' if blocking else 'ignore','scan_generated':True}
        boxes.append(box)
        # World-space corners must use the same yaw and signed base elevation
        # as the object subsequently consumed by the collision model.
        a=math.radians(box['rotation_deg']); ca,sa=math.cos(a),math.sin(a)
        for dx in (-width/2,width/2):
            for dy in (-depth/2,depth/2):
                pts.append((x+dx*ca-dy*sa,y+dx*sa+dy*ca,z))
    for w in walls:add_box(w,'wall','3D-Scan',True)
    for o in objs:add_box(o,'box','3D-Scan',True)
    # Doors/windows are openings and therefore visual hints, not blockers.
    for o in doors:add_box(o,'door','3D-Scan',False)
    for o in windows:add_box(o,'box','3D-Scan',False)
    return _normalize_boxes(ScanData(path,'roomplan_json',pts,boxes,0,0,0,'Apple RoomPlan JSON'))


def _axis_map(p, up_axis: str):
    x,y,z=p
    if up_axis.upper()=='Y': return (x,-z,y)
    return (x,y,z)


def _normalize_points(points: list[tuple[float,float,float]], up_axis='Y'):
    pp=[_axis_map(p,up_axis) for p in points]
    minx=min(p[0] for p in pp); miny=min(p[1] for p in pp); minz=min(p[2] for p in pp)
    return [(p[0]-minx,p[1]-miny,p[2]-minz) for p in pp]


def _columns_from_points(points: list[tuple[float,float,float]], voxel=.40, max_columns=320) -> list[dict]:
    if not points:return []
    h=max(p[2] for p in points)
    cells={}
    # Ignore floor/ceiling shells; keep furniture/walls between them.
    lo=.10; hi=max(lo+.05,h-.10)
    for x,y,z in points:
        if z<lo or z>hi: continue
        key=(int(x/voxel),int(y/voxel))
        a=cells.get(key)
        if a is None: cells[key]=[z,z,1]
        else: a[0]=min(a[0],z); a[1]=max(a[1],z); a[2]+=1
    rows=[]
    # Prioritise denser cells, then restore spatial ordering. Single sparse scan points are usually noise.
    selected=sorted(cells.items(),key=lambda kv:kv[1][2],reverse=True)[:max_columns]
    for i,((ix,iy),(z0,z1,n)) in enumerate(selected,1):
        height=max(voxel*.45,z1-z0+voxel*.35)
        rows.append({'id':f'scan_{i:03d}','name':f'Scanfläche {i:03d}','type':'box','x':(ix+.5)*voxel,'y':(iy+.5)*voxel,
                     'z':max(0,z0-voxel*.18),'width':voxel*.94,'depth':voxel*.94,'height':height,'rotation_deg':0.0,
                     'color':'#58616b','group':'3D-Scan','beam_blocking':True,'light_behavior':'obstacle','scan_generated':True,'scan_density':n})
    return rows


def _normalize_boxes(scan: ScanData) -> ScanData:
    if not scan.objects:return scan
    _check_points(scan.points)
    minx=min(p[0] for p in scan.points); miny=min(p[1] for p in scan.points); minz=min(o['z'] for o in scan.objects)
    maxx=max(p[0] for p in scan.points); maxy=max(p[1] for p in scan.points); maxz=max(o['z']+o['height'] for o in scan.objects)
    for i,o in enumerate(scan.objects,1):
        o['x']-=minx; o['y']-=miny; o['z']=max(0,o['z']-minz); o['id']=o.get('id') or f'scan_{i:03d}'
    scan.points=[(p[0]-minx,p[1]-miny,max(0,p[2]-minz)) for p in scan.points]
    scan.width=max(.1,maxx-minx); scan.depth=max(.1,maxy-miny); scan.height=max(.1,maxz-minz)
    return scan


def load_scan(path: str, *, up_axis: str='Y', voxel: float=.40, max_columns: int=320) -> ScanData:
    info=os.stat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SCAN_BYTES:
        raise ValueError('Expected a regular scan file of at most 64 MiB.')
    if up_axis.upper() not in ('Y','Z'):
        raise ValueError('Expected Y or Z as up axis.')
    if not math.isfinite(float(voxel)) or float(voxel) <= 0 or not 1 <= max_columns <= 10_000:
        raise ValueError('Invalid voxel or column limit.')
    ext=os.path.splitext(path)[1].lower()
    if ext=='.json':
        scan=_read_roomplan(path)
        _check_points(scan.points)
        if not all(math.isfinite(v) for v in (scan.width,scan.depth,scan.height)) or any(not math.isfinite(o[k]) for o in scan.objects for k in ('x','y','z','width','depth','height','rotation_deg')):
            raise ValueError('RoomPlan contains non-finite geometry.')
        return scan
    if ext=='.obj': pts=_read_obj(path); fmt='obj'
    elif ext=='.ply': pts=_read_ply(path); fmt='ply'
    else: raise ValueError('Unterstützt werden RoomPlan-JSON, OBJ und PLY.')
    pts=_check_points(_normalize_points(pts,up_axis))
    width=max(p[0] for p in pts); depth=max(p[1] for p in pts); height=max(p[2] for p in pts)
    objects=_columns_from_points(pts,max(.15,float(voxel)),max_columns)
    return ScanData(path,fmt,pts,objects,width,depth,height,f'{fmt.upper()} Punkt-/Meshscan; {up_axis.upper()}-Achse ist oben')


def apply_scan(room_raw: dict, scan: ScanData, *, replace_previous: bool=True, adopt_room_size: bool=True) -> dict:
    out=json.loads(json.dumps(room_raw))
    objs=list(out.get('objects',[]))
    if replace_previous: objs=[o for o in objs if not bool(o.get('scan_generated')) and str(o.get('group',''))!='3D-Scan']
    existing={str(o.get('id')) for o in objs}
    for i,o0 in enumerate(scan.objects,1):
        o=dict(o0); base=str(o.get('id') or f'scan_{i:03d}'); oid=base; n=2
        while oid in existing: oid=f'{base}_{n}'; n+=1
        o['id']=oid; existing.add(oid); objs.append(o)
    out['objects']=objs
    out.setdefault('scan_sources',[])
    out['scan_sources']=[s for s in out['scan_sources'] if str(s.get('path'))!=os.path.basename(scan.source)]
    out['scan_sources'].append({'path':os.path.basename(scan.source),'format':scan.format,'width':round(scan.width,3),'depth':round(scan.depth,3),'height':round(scan.height,3),'objects':len(scan.objects),'note':scan.note})
    if adopt_room_size:
        rr=out.setdefault('room',{}); rr['width']=round(max(.5,scan.width),3); rr['depth']=round(max(.5,scan.depth),3); rr['height']=round(max(2.0,scan.height),3)
        # Keep the global room zone in sync; user can refine stage/dancefloor later.
        found=False
        for z in out.get('zones',[]):
            if z.get('name')=='room': z.update(x=0.0,y=0.0,width=rr['width'],depth=rr['depth']); found=True
        if not found: out.setdefault('zones',[]).insert(0,{'name':'room','label':'Raum','x':0.0,'y':0.0,'width':rr['width'],'depth':rr['depth']})
    return out

def main(argv=None):
    """Convert an explicitly selected local scan into a new room JSON file."""
    import argparse
    from pathlib import Path
    import sys

    parser = argparse.ArgumentParser(description="Offline scan to a new JoLight room file")
    parser.add_argument("scan")
    parser.add_argument("--up-axis", choices=("Y","Z"), default="Y")
    parser.add_argument("--voxel", type=float, default=.4)
    parser.add_argument("--output", required=True, help="New JSON file; existing files are not replaced")
    args = parser.parse_args(argv)
    try:
        scan = load_scan(args.scan, up_axis=args.up_axis, voxel=args.voxel)
        out = apply_scan({"room":{"name":"Imported room"}, "fixtures":[], "objects":[]},scan)
        payload = json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False)+"\n"
        with Path(args.output).open("x", encoding="utf-8") as handle:
            handle.write(payload)
        print(f"Imported {scan.format}: {len(scan.objects)} virtual objects")
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Scan import failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
