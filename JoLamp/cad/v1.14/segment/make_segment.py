from pathlib import Path
from collections import Counter
import math,struct,json
# Same outer outline as full candidate for two adjacent mounting faces.
# Open arc endpoints at rail edges; the floor dimensions are identical.
raw=[]
for j,w in enumerate((10.6,12.6)):
 a=j*math.pi/3;c,s=math.cos(a),math.sin(a)
 for r,t in [(25.65,-w/2-1.5),(25.65,-w/2-.3),(25,-w/2),(25,w/2),(25.65,w/2+.3),(25.65,w/2+1.5)]:
  raw.append((r*c-t*s,r*s+t*c))
xy=[]
for p,q in zip(raw,raw[1:]):
 d=math.atan2(p[0]*q[1]-p[1]*q[0],p[0]*q[0]+p[1]*q[1]);assert d>0
 n=max(1,math.ceil(d/math.radians(1.2)))
 xy.extend(tuple(p[k]+(q[k]-p[k])*i/n for k in (0,1)) for i in range(n))
xy.append(raw[-1])
N=len(xy);h=10
vs=[]
for z in (0,h):
 vs.extend((round(x,8),round(y,8),z) for x,y in xy)
 vs.extend((round(23*x/math.hypot(x,y),8),round(23*y/math.hypot(x,y),8),z) for x,y in xy)
def ix(k,i,inner=False):return k*2*N+int(inner)*N+i
faces=[]
def quad(a,b,c,d):faces.extend([(a,b,c),(a,c,d)])
for i in range(N-1):
 j=i+1
 quad(ix(0,i),ix(0,j),ix(1,j),ix(1,i))
 quad(ix(0,i,True),ix(1,i,True),ix(1,j,True),ix(0,j,True))
 quad(ix(0,i,True),ix(0,j,True),ix(0,j),ix(0,i))
 quad(ix(1,i,True),ix(1,i),ix(1,j),ix(1,j,True))
quad(ix(0,0,True),ix(0,0),ix(1,0),ix(1,0,True))
i=N-1
quad(ix(0,i,True),ix(1,i,True),ix(1,i),ix(0,i))
edges=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
dirs=Counter((a,b) for f in faces for a,b in zip(f,f[1:]+f[:1]))
assert set(edges.values())=={2} and all(v==dirs[b,a]==1 for (a,b),v in dirs.items())
tris=[tuple(vs[i] for i in f) for f in faces]
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert vol>0
with open('nutprobe.stl','wb') as f:
 f.write(b'JoLamp V1.14 LED groove coupon'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('nutprobe.scad').write_text('polyhedron(points='+json.dumps(vs)+',faces='+json.dumps([list(reversed(f)) for f in faces])+',convexity=10);\n')
Path('geometry.json').write_text(json.dumps({'height_mm':h,'groove_widths_mm':[10.6,12.6],'groove_depth_mm':.65,'floor_radius_mm':25,'inner_radius_mm':23,'volume_mm3':vol,'closed_consistently_wound_mesh':True,'scope':'two adjacent LED grooves, not a mating fit or wiring test'},indent=2))
print('volume',vol)
