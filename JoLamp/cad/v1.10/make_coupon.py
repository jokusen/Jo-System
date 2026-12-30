from pathlib import Path
import math,struct,json
from collections import Counter
# Shortened flange for fit test only. Functional diameters and engagement length from V1.6.
profile=[(20,0),(25,0),(25,1.6),(22.85,1.6),(22.85,6.3),(22.55,6.6),(20,6.6)]
n=240
def pt(j,i):
 r,z=profile[j];a=2*math.pi*(i%n)/n
 return tuple(round(v,8) for v in (r*math.cos(a),r*math.sin(a),z))
tris=[]
for j in range(len(profile)):
 k=(j+1)%len(profile)
 for i in range(n):
  a,b,c,d=pt(j,i),pt(j,i+1),pt(k,i+1),pt(k,i)
  tris.extend([(a,b,c),(a,c,d)])
edges=Counter(tuple(sorted((a,b))) for t in tris for a,b in zip(t,t[1:]+t[:1]))
assert set(edges.values())=={2}
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert vol>0
with open('steckprobe.stl','wb') as f:
 f.write(b'JoLamp V1.10 simple fit coupon'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('steckprobe.scad').write_text('// JoLamp V1.10 Steckpassprobe, mm\n$fn=240;\nrotate_extrude() polygon('+json.dumps(profile)+');\n')
g={'spigot_od_mm':45.7,'tube_id_mm':46,'radial_nominal_clearance_mm':.15,'engagement_mm':5,'lead_in_chamfer_mm':.3,'coupon_flange_od_mm':50,'coupon_flange_height_mm':1.6,'bore_mm':40,'volume_mm3':vol,'closed_edges':True,'scope':'fit coupon only; reuse original V1.6 50/46 tube; full 64x4 flange not printed; no retention claim'}
Path('geometry.json').write_text(json.dumps(g,indent=2));print(g)
