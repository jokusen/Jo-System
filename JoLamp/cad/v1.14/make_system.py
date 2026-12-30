from pathlib import Path
from collections import Counter
import math,struct,json
R=Path('.')
def make(name,h,widths):
 # Six flat mounting floors at radius 25, raised rail shoulders 0.65.
 # Each slot has a 0.3 mm side lead-in; 1.2 mm flat shoulder outside.
 raw=[]
 for j,w in enumerate(widths):
  a=j*math.pi/3;c,s=math.cos(a),math.sin(a)
  for r,t in [(25.65,-w/2-1.5),(25.65,-w/2-.3),(25,-w/2),(25,w/2),(25.65,w/2+.3),(25.65,w/2+1.5)]:
   raw.append((r*c-t*s,r*s+t*c))
 # resample straight edges for round end collars; keep exact corners
 xy=[]
 for p,q in zip(raw,raw[1:]+raw[:1]):
  d=math.atan2(p[0]*q[1]-p[1]*q[0],p[0]*q[0]+p[1]*q[1]);assert 0<d<math.pi/3
  n=max(1,math.ceil(d/math.radians(1.2)))
  xy.extend(tuple(p[k]+(q[k]-p[k])*i/n for k in (0,1)) for i in range(n))
 radii=[math.hypot(*p) for p in xy];angles=[math.atan2(p[1],p[0]) for p in xy]
 assert min(radii)>=25-1e-8 and max(radii)<28
 N=len(xy)
 zs=[0,5,9,h-9,h-5,h]
 assert zs==sorted(set(zs))
 vertices=[]
 for z in zs:
  for i,a in enumerate(angles):
   x,y=xy[i] if z in (9,h-9) else (25*math.cos(a),25*math.sin(a))
   vertices.append((round(x,8),round(y,8),z))
  vertices.extend((round(23*math.cos(a),8),round(23*math.sin(a),8),z) for a in angles)
 # polygonal bore follows same stations but remains round
 def ix(k,i,inner=False):return k*2*N+int(inner)*N+i%N
 faces=[]
 def quad(a,b,c,d):faces.extend([(a,b,c),(a,c,d)])
 for i in range(N):
  j=(i+1)%N
  for k in range(len(zs)-1):
   quad(ix(k,i),ix(k,j),ix(k+1,j),ix(k+1,i))
   quad(ix(k,i,True),ix(k+1,i,True),ix(k+1,j,True),ix(k,j,True))
  quad(ix(0,i,True),ix(0,j,True),ix(0,j),ix(0,i))
  k=len(zs)-1
  quad(ix(k,i,True),ix(k,i),ix(k,j),ix(k,j,True))
 edges=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
 dirs=Counter((a,b) for f in faces for a,b in zip(f,f[1:]+f[:1]))
 assert set(edges.values())=={2} and all(v==dirs[b,a]==1 for (a,b),v in dirs.items())
 tris=[tuple(vertices[i] for i in f) for f in faces]
 vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
 assert vol>0
 with open(name+'.stl','wb') as f:
  f.write(b'JoLamp V1.14 modular LED carrier'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
  for a,b,c in tris:
   u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
 # OpenSCAD uses clockwise outward winding for polyhedron.
 Path(name+'.scad').write_text('// JoLamp V1.14; editable parametric generator make_system.py\npolyhedron(points='+json.dumps(vertices)+',faces='+json.dumps([list(reversed(f)) for f in faces])+',convexity=10);\n')
 report={'name':name,'height_mm':h,'bore_mm':46,'end_od_mm':50,'end_socket_depth_mm':5,'floor_widths_mm':widths,'depth_mm':.65,'floor_radius_mm':25,'min_nominal_floor_wall_mm':2,'max_envelope_diameter_mm':2*max(radii),'groove_straight_length_mm':h-18,'transition_height_mm':4,'max_radial_overhang_per_layer_mm':(max(radii)-25)/4*.2,'volume_mm3':vol,'closed_consistently_wound_mesh':True,'cable_openings':'not yet implemented; separate routing design pending','status':'coupon' if h<30 else 'draft only, upper interface and cable routing pending'}
 Path(name+'.json').write_text(json.dumps(report,indent=2));print(report,flush=True)
make('passprobe',25,[10.6,12.6]*3)
make('zylinder_133_nut10p6_ENTWURF',133,[10.6]*6)
make('zylinder_133_nut12p6_ENTWURF',133,[12.6]*6)
