from pathlib import Path
from collections import Counter
import math,struct,json,argparse
p=argparse.ArgumentParser();p.add_argument('--height',type=float,default=128);h=p.parse_args().height
assert 10<h<=128
ri,ro=23,25
w=8;depth=5
# Arc begins at positive x edge of the +Y cable slot. Retain exactly 8mm width on inner and outer radii.
# Each paired arc station uses same fraction between corresponding boundary angles.
n=180
def angle(r,i):
 a=math.asin(w/(2*r))
 if i<=n:return math.pi/2+a+(2*math.pi-2*a)*i/n
 raise ValueError(i)
def pt(r,i,z):
 a=angle(r,i);return (round(r*math.cos(a),8),round(r*math.sin(a),8),round(z,8))
tris=[]
def quad(a,b,c,d):tris.extend([(a,b,c),(a,c,d)])
# Ring has n retained arc cells plus one slot cell connecting n to 0;
# slot cell below notch contains curved circumference, split into 12 stations instead.
# Rebuild with retained arc and 12 paired short-arc stations.
m=12
def a2(r,i):
 a=math.asin(w/(2*r))
 if i<=n:return angle(r,i)
 return math.pi/2-a+2*math.pi+2*a*(i-n)/m
N=n+m
def point(r,i,z):
 a=a2(r,i%N);return (round(r*math.cos(a),8),round(r*math.sin(a),8),round(z,8))
# Outer wall normals outward, inner wall inward, ring caps horizontal.
for i in range(N):
 j=(i+1)%N
 for z0,z1 in [(0,h-depth)]+([(h-depth,h)] if i<n else []):
  a,b,c,d=point(ro,i,z0),point(ro,j,z0),point(ro,j,z1),point(ro,i,z1)
  quad(a,b,c,d)
  a,b,c,d=point(ri,i,z0),point(ri,i,z1),point(ri,j,z1),point(ri,j,z0)
  quad(a,b,c,d)
 quad(point(ri,i,0),point(ri,j,0),point(ro,j,0),point(ro,i,0))
 z=h if i<n else h-depth
 quad(point(ri,i,z),point(ro,i,z),point(ro,j,z),point(ri,j,z))
# Close two vertical slot sides, normal points into slot.
quad(point(ri,0,h-depth),point(ro,0,h-depth),point(ro,0,h),point(ri,0,h))
quad(point(ri,n,h-depth),point(ri,n,h),point(ro,n,h),point(ro,n,h-depth))
edges=Counter(tuple(sorted((a,b))) for t in tris for a,b in zip(t,t[1:]+t[:1]))
assert set(edges.values())=={2},Counter(edges.values())
directed=Counter((a,b) for t in tris for a,b in zip(t,t[1:]+t[:1]))
assert all(directed[b,a]==v==1 for (a,b),v in directed.items())
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert vol>0
assert abs(vol-(math.pi*(ro*ro-ri*ri)*h-w*depth*(ro-ri)))/vol<.001
with open('ledzylinder.stl','wb') as f:
 f.write(b'JoLamp V1.13 LED tube'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('ledzylinder.scad').write_text(f'''// JoLamp V1.13 – nominal tube; source generator make_tube.py defines exported mesh
// height dependent on actual deckel seating; no top fastener specified
$fn=240;
height={h};
od=50;
id=46;
slot_width=8;
slot_depth=5;
difference() {{
 cylinder(d=od,h=height);
 translate([0,0,-0.1]) cylinder(d=id,h=height+0.2);
 translate([-slot_width/2,22,height-slot_depth]) cube([slot_width,5,slot_depth+0.1]);
}}
''')
g={'height_mm':h,'od_mm':50,'id_mm':46,'wall_mm':2,'slot_width_mm':8,'slot_depth_mm':5,'closed_edges':True,'consistent_winding':True,'volume_mm3':vol,'height_basis':'measured glass interior 135 minus 3 bottom clearance minus 4 flange; actual adapter intrusion unknown','top_attachment':'not designed; cable notch only','status':'candidate pending physical height check','triangles':len(tris)}
Path('geometry.json').write_text(json.dumps(g,indent=2));print(g)
