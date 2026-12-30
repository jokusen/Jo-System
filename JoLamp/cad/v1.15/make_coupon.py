from pathlib import Path
from collections import Counter
import math,struct,json
# Original accepted mounting plane and rails. Two 3 x 6 openings.
# Bottom corners chamfered 0.3; 45 degree roof terminates at 0.4 mm.
rows=[(0,1.5),(3,1.2),(3.3,1.5),(7.7,1.5),(9,.2),(15,1.2),(15.3,1.5),(19.7,1.5),(21,.2),(24,1.5)]
N=10
vs=[]
for z,b in rows:
 ts=[-6.8,-5.6,-5.3,-3.5,-b,b,3.5,5.3,5.6,6.8]
 for t in ts:
  r=25+.65*max(0,min(1,(abs(t)-5.3)/.3))
  vs.append((round(r,8),round(t,8),z))
 for t in ts:
  # identical radial inner mapping as prior groove coupon
  r=25+.65*max(0,min(1,(abs(t)-5.3)/.3))
  f=23/math.hypot(r,t)
  vs.append((round(r*f,8),round(t*f,8),z))
def idx(k,i,inner=0):return k*2*N+inner*N+i
boundary={}
for k in range(len(rows)-1):
 for i in range(N-1):
  if i==4 and k in (1,2,3,5,6,7):continue
  a,b,c,d=idx(k,i),idx(k,i+1),idx(k+1,i+1),idx(k+1,i)
  A,B,C,D=idx(k,i,1),idx(k,i+1,1),idx(k+1,i+1,1),idx(k+1,i,1)
  for face in [(a,b,c,d),(A,D,C,B),(a,d,D,A),(b,B,C,c),(a,A,B,b),(d,c,C,D)]:
   key=tuple(sorted(face))
   if key in boundary:del boundary[key]
   else:boundary[key]=face
faces=[]
for a,b,c,d in boundary.values():faces.extend([(a,b,c),(a,c,d)])
edges=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
dirs=Counter((a,b) for f in faces for a,b in zip(f,f[1:]+f[:1]))
assert set(edges.values())=={2} and all(v==dirs[b,a]==1 for (a,b),v in dirs.items())
tris=[tuple(vs[i] for i in f) for f in faces]
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert vol>0
with open('kabelprobe.stl','wb') as f:
 f.write(b'JoLamp V1.15 cable opening coupon'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('kabelprobe.scad').write_text('// Editable mesh source: make_coupon.py\npolyhedron(points='+json.dumps(vs)+',faces='+json.dumps([list(reversed(f)) for f in faces])+',convexity=10);\n')
Path('geometry.json').write_text(json.dumps({'height_mm':24,'groove_width_mm':10.6,'groove_depth_mm':.65,'holes':2,'opening_max_width_mm':3,'opening_height_mm':6,'full_width_vertical_section_mm':4.4,'bottom_chamfer_mm':.3,'roof_slope_deg':45,'roof_flat_width_mm':.4,'hole_z_ranges_mm':[[3,9],[15,21]],'inner_radius_mm':23,'outer_floor_mm':25,'volume_mm3':vol,'closed_consistently_wound_mesh':True,'scope':'short single groove coupon; evaluate cable fit and soldered strip seating; not full assembly'},indent=2))
print('volume',vol,'faces',len(faces))
