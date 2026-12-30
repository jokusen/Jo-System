from pathlib import Path
import math,collections,struct,json
N=192;M=32
Z=[2.71999,2.62044,2.52513,2.43405,2.34721,2.26462,2.18625,2.11211,2.04222,1.97655,1.91513,1.85794,1.80499,1.75627,1.71179,1.67155,1.63554,1.60378,1.57625,1.55295,1.53387,1.51906,1.50847,1.50211,1.49998]
groove=[(round(48.3+i*.1,1),round(2.8-v,5)) for i,v in enumerate(Z+Z[-2::-1])]
profile=[(20,-5),(22.6,-5),(22.9,-4.7),(22.9,0),(48.3,0)]+groove+[(53.1,0),(54.25,0),(54.25,-2.2),(57.5,-2.2),(57.5,4),(20,4)]
def circle(r,i,n=N,cx=0,cy=0):
 a=2*math.pi*(i%n)/n
 return (round(cx+r*math.cos(a),8),round(cy+r*math.sin(a),8))
def angle(p,c):return math.atan2(p[1]-c[1],p[0]-c[0])%(2*math.pi)
def center(q):return (25 if q in (0,3) else -25,29.25 if q in (0,1) else -29.25)
def sector_cap(r1,r2,rh,q):
 k=N//4;a=q*k;b=a+k
 outer=[circle(r2,i) for i in range(a,b+1)]+[circle(r1,i) for i in range(b,a-1,-1)]
 cx,cy=center(q);c=(cx,cy)
 hole=[circle(rh,i,M,cx,cy) for i in range(M)]
 A=sorted((angle(p,c),p) for p in outer);B=sorted((angle(p,c),p) for p in hole)
 p=A[-1][1];h=B[-1][1];faces=[]
 for _,kind,q in sorted([(v,0,p) for v,p in A]+[(v,1,p) for v,p in B]):
  faces.append((p,q,h))
  if kind==0:p=q
  else:h=q
 def area2(p):
  return sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(p,p[1:]+p[:1]))
 assert all(area2(t)>0 for t in faces)
 assert abs(sum(area2(t) for t in faces)-(area2(outer)-area2(hole)))<1e-5
 return faces
def p3(p,i):return (*circle(p[0],i),p[1])
tris=[]
def quad(a,b,c,d):tris.extend([(a,b,c),(a,c,d)])
for p,q in zip(profile,profile[1:]+profile[:1]):
 if (p,q) in (((22.9,0),(48.3,0)),((57.5,4),(20,4))):continue
 for i in range(N):quad(p3(p,i),p3(p,i+1),p3(q,i+1),p3(q,i))
for q in range(4):
 for t in sector_cap(22.9,48.3,3.1,q):tris.append(tuple((*p,0) for p in t[::-1]))
 for t in sector_cap(20,57.5,1.6,q):tris.append(tuple((*p,4) for p in t))
 cx,cy=center(q)
 for (r,z),(s,w) in zip([(3.1,0),(1.6,1.5)],[(1.6,1.5),(1.6,4)]):
  for i in range(M):quad((*circle(r,i,M,cx,cy),z),(*circle(s,i,M,cx,cy),w),(*circle(s,i+1,M,cx,cy),w),(*circle(r,i+1,M,cx,cy),z))
tris=[tuple((x,-y,round(4-z,8)) for x,y,z in t) for t in tris]
edges=collections.Counter(tuple(sorted((a,b))) for t in tris for a,b in zip(t,t[1:]+t[:1]))
dirs=collections.Counter((a,b) for t in tris for a,b in zip(t,t[1:]+t[:1]))
assert set(edges.values())=={2} and all(v==dirs[b,a]==1 for (a,b),v in dirs.items())
verts=set(p for t in tris for p in t)
assert len(verts)-len(edges)+len(tris)==-8
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert abs(vol-39420.5)<2,vol
with open('auflage.stl','wb') as f:
 f.write(b'JoLamp V1.20 recovered V03d profile'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>0;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('auflage.scad').write_text('// JoLamp V1.20 recovered meridian; print top face on bed\n$fn=192;\ntranslate([0,0,4])rotate([180,0,0])difference(){\nrotate_extrude()polygon('+json.dumps(profile)+');\nfor(x=[-25,25],y=[-29.25,29.25]){translate([x,y,-.1])cylinder(d=3.2,h=4.2,$fn=32);translate([x,y,0])cylinder(d1=6.2,d2=3.2,h=1.5,$fn=32);}\n}\n')
g={'version':'1.20','original_archive_sha256':'7AF406C351520BB24EDE36AAEEA55A2A42C8772B920A4E4192BC7A7831BBE9F3','original_ring_sha256':'8172A0631FE74C5FAEE62EA0A2E8EC1BD242F9DED7C68C75760ECE4E1D2CCABB','original_profile_mm':groove,'od_mm':115,'collar_id_mm':108.5,'collar_depth_mm':2.2,'groove_radius_mm':50.7,'groove_width_mm':4.8,'groove_depth_mm':1.30002,'angular_stations':192,'plate_h_mm':4,'spigot_od_mm':45.8,'spigot_h_mm':5,'bore_mm':40,'rail_mount_pitch_mm':[50,58.5],'rail_mount_d_mm':3.2,'countersink_d_mm':6.2,'countersink_depth_mm':1.5,'volume_mm3':vol,'triangles':len(tris),'closed_mesh':True,'datum':'original print z2.8 -> assembly z0 = tube shoulder, actual 140mm fit pending','status':'prototype support only; rails, electronics, contact hardware and lid not physically verified'}
Path('geometry.json').write_text(json.dumps(g,indent=2));print('mesh',len(tris),'vol',vol,flush=True)
