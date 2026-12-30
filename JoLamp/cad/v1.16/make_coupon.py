from pathlib import Path
from collections import Counter
import math,struct,json
# Original accepted mounting plane and rails. Two 3 x 6 openings.
# Bottom corners chamfered 0.3; 45 degree roof terminates at 0.4 mm.
# 6 mm full-depth pocket, then 3 shrinking 0.2 mm steps to avoid an unsupported roof.
# Coordinate x decreases into the tube. Layer 0 is outermost; 5 is inner wall.
rows=[(0,1.5),(3,1.2),(3.3,1.5),(7.7,1.5),(9,.2),(9.2,.2),(9.4,.2),(9.6,.2),(15,1.2),(15.3,1.5),(19.7,1.5),(21,.2),(21.2,.2),(21.4,.2),(21.6,.2),(24,1.5)]
N=10
vs=[]
for z,b in rows:
 ts=[-6.8,-5.6,-5.3,-3.5,-b,b,3.5,5.3,5.6,6.8]
 for l in range(6):
  for t in ts:
   r=25+.65*max(0,min(1,(abs(t)-5.3)/.3))
   if l<5:x,y=r-.2*l,t
   else:
    f=23/math.hypot(r,t);x,y=r*f,t*f
   vs.append((round(x,8),round(y,8),z))
def idx(k,i,l):return k*6*N+l*N+i
boundary={}
for k in range(len(rows)-1):
 z=rows[k][0]
 hole=3<=z<9 or 15<=z<21
 pocket_layers=4 if hole else {9:3,9.2:2,9.4:1,21:3,21.2:2,21.4:1}.get(z,0)
 for i in range(N-1):
  for l in range(5):
   if hole and i==4:continue
   if 2<=i<=6 and l<pocket_layers:continue
   a,b,c,d=idx(k,i,l),idx(k,i+1,l),idx(k+1,i+1,l),idx(k+1,i,l)
   A,B,C,D=idx(k,i,l+1),idx(k,i+1,l+1),idx(k+1,i+1,l+1),idx(k+1,i,l+1)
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
with open('loettaschenprobe.stl','wb') as f:
 f.write(b'JoLamp V1.16 rear solder pocket coupon'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('loettaschenprobe.scad').write_text('// Editable mesh source: make_coupon.py\npolyhedron(points='+json.dumps(vs)+',faces='+json.dumps([list(reversed(f)) for f in faces])+',convexity=10);\n')
Path('geometry.json').write_text(json.dumps({'height_mm':24,'groove_width_mm':10.6,'groove_depth_mm':.65,'holes':2,'pocket_width_mm':10.6,'pocket_full_depth_length_mm':6,'pocket_depth_mm':.8,'pocket_roof_transition_mm':.6,'remaining_center_wall_mm':1.2,'pocket_z_ranges_mm':[[3,9.6],[15,21.6]],'opening_max_width_mm':3,'opening_height_mm':6,'full_width_vertical_section_mm':4.4,'bottom_chamfer_mm':.3,'roof_slope_deg':45,'roof_flat_width_mm':.4,'hole_z_ranges_mm':[[3,9],[15,21]],'inner_radius_mm':23,'outer_floor_mm':25,'volume_mm3':vol,'closed_consistently_wound_mesh':True,'scope':'short single groove coupon; evaluate rear solder pads, cable fit and soldered strip seating; not full assembly'},indent=2))
print('volume',vol,'faces',len(faces))
