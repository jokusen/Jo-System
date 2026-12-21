from pathlib import Path
from collections import Counter
import math,struct,json
H=133.;ri=23.;ro=25.
# z datum: bottom of tube. Strip begins at 8.25, ends at 123.75.
# Holes centered under end pads; upper roof extends into taper but not 5 mm socket.
# Pocket floor full depth for 6mm, followed by 0.8mm 45-degree transition.
lower=[(8,1.2),(8.3,1.5),(12.7,1.5),(14,.2)]
upper=[(119.5,3.7),(119.8,4),(123.7,4),(127.5,.2)]
pockets=[(8,14,14.8),(118.25,124.25,125.05)]
zs=sorted(set([0,5,8,125,128,133]+[z for a in (lower,upper) for z,b in a]+[z for a,b,c in pockets for z in (a,b,b+.2,b+.4,b+.6,c)]))
def hole(z):
 for arr in (lower,upper):
  if arr[0][0]<=z<=arr[-1][0]:
   for (a,b),(c,d) in zip(arr,arr[1:]):
    if a<=z<=c:return b+(d-b)*(z-a)/(c-a)
 return None
def depth(z):
 for a,b,c in pockets:
  if a<=z<b:return 4
  if b<=z<c:return max(0,3-int((z-b+1e-6)/.2))
 return 0
# each sector from rail edge to next rail edge: floor exact, circular bore angular spacing ~1.2 deg
# keep fixed node counts per interval, so apertures do not create T-junctions.
# floor intervals are indexed explicitly and subdivided at most 1.2 mm.
counts=[1,1,1,2,2,2,2,2,1,1,1]
# base t array: rails plus inner bounds for hole and pocket. Central hole cell spans -b..b.
def stations(z):
 b=hole(z) or 1.5
 ts=[-6.8,-5.6,-5.3,-4.5,-b,b,4.5,5.3,5.6,6.8]
 # split every non-hole interval with fixed subdivisions; hole interval single
 pts=[];tags=[]
 for i,(t,u) in enumerate(zip(ts,ts[1:])):
  n=6 if i==4 else 3*max(1,math.ceil((abs(u-t) if i not in (3,5) else 4.3)/1.0))
  # for varying intervals 3 and 5 n constant, all others fixed
  for k in range(n):
   x=t+(u-t)*k/n
   r=25+.65*max(0,min(1,(abs(x)-5.3)/.3))
   pts.append((r,x));tags.append(i)
 pts.append((25.65,6.8))
 # bridge to next sector first vertex; radial directions continuous, segment ~1mm
 c,s=math.cos(math.pi/3),math.sin(math.pi/3)
 end=(25.65*c+6.8*s,25.65*s-6.8*c)
 start=pts[-1]
 for k in range(30):
  if k:pts.append(tuple(start[i]+(end[i]-start[i])*k/30 for i in (0,1)))
  tags.append(9)
 assert len(pts)==len(tags)
 return pts,tags
N=len(stations(0)[0])*6
vs=[]; alltags=[]
for z in zs:
 pts,tags=stations(z);alltags.append(tags*6)
 fac=max(0,min(1,(z-5)/3,(128-z)/3))
 for l in range(6):
  for j in range(6):
   a=j*math.pi/3;c,s=math.cos(a),math.sin(a)
   for x,y in pts:
    rad=math.hypot(x,y);ux,uy=x/rad,y/rad
    xo=25*ux*(1-fac)+x*fac;yo=25*uy*(1-fac)+y*fac
    if l==5:xx,yy=23*ux,23*uy
    else:
     # exact normal pocket depth on mounting plane; elsewhere blend to radial offsets
     f=fac if abs(y)<=5.3 and x==25 else 0
     xx=xo-.2*l*(f+(1-f)*ux);yy=yo-.2*l*(1-f)*uy
    vs.append((round(xx*c-yy*s,8),round(xx*s+yy*c,8),round(z,8)))
assert all(t==alltags[0] for t in alltags)
def idx(k,l,i):return (k*6+l)*N+i%N
boundary={}
for k,(z0,z1) in enumerate(zip(zs,zs[1:])):
 mid=(z0+z1)/2;is_hole=hole(mid) is not None;pd=depth(mid)
 for i,tag in enumerate(alltags[k]):
  for l in range(5):
   if tag==4 and is_hole:continue
   if 2<=tag<=6 and l<pd:continue
   a,b,c,d=idx(k,l,i),idx(k,l,i+1),idx(k+1,l,i+1),idx(k+1,l,i)
   A,B,C,D=idx(k,l+1,i),idx(k,l+1,i+1),idx(k+1,l+1,i+1),idx(k+1,l+1,i)
   for face in [(a,b,c,d),(A,D,C,B),(a,d,D,A),(b,B,C,c),(a,A,B,b),(d,c,C,D)]:
    key=tuple(sorted(face))
    if key in boundary:del boundary[key]
    else:boundary[key]=face
faces=[]
for a,b,c,d in boundary.values():faces.extend([(a,b,c),(a,c,d)])
edges=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
dirs=Counter((a,b) for f in faces for a,b in zip(f,f[1:]+f[:1]))
assert set(edges.values())=={2} and all(v==dirs[b,a]==1 for (a,b),v in dirs.items())
used=sorted({i for f in faces for i in f}); remap={v:i for i,v in enumerate(used)}
vertices=[vs[i] for i in used];faces=[tuple(remap[i] for i in f) for f in faces]
assert len(vertices)==len(set(vertices))
# one closed connected orientable shell with 13 through-holes (bore + 12 cable holes)
e=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
chi=len(vertices)-len(e)+len(faces);assert chi==-24,chi
tris=[tuple(vertices[i] for i in f) for f in faces]
vol=sum(sum(a[i]*(b[(i+1)%3]*c[(i+2)%3]-b[(i+2)%3]*c[(i+1)%3]) for i in range(3)) for a,b,c in tris)/6
assert 40000<vol<60000,vol
with open('ledzylinder.stl','wb') as f:
 f.write(b'JoLamp V1.18 six grooves twelve holes'.ljust(80,b' '));f.write(struct.pack('<I',len(tris)))
 for a,b,c in tris:
  u=[b[i]-a[i] for i in range(3)];v=[c[i]-a[i] for i in range(3)];nn=[u[(i+1)%3]*v[(i+2)%3]-u[(i+2)%3]*v[(i+1)%3] for i in range(3)];l=math.sqrt(sum(x*x for x in nn));assert l>1e-9;f.write(struct.pack('<12fH',*(x/l for x in nn),*a,*b,*c,0))
Path('ledzylinder.scad').write_text('// JoLamp V1.18, editable generator make_tube.py\npolyhedron(points='+json.dumps(vertices)+',faces='+json.dumps([list(reversed(f)) for f in faces])+',convexity=20);\n')
report={'version':'1.18','height_mm':H,'tube_id_mm':46,'collar_od_mm':50,'collars_z_mm':[[0,5],[128,133]],'grooves':6,'groove_width_mm':10.6,'groove_depth_mm':.65,'straight_range_mm':[8,125],'strip_length_mm':115.5,'strip_range_mm':[8.25,123.75],'strip_count':6,'leds_total':42,'lower_opening_mm':[3,6],'lower_opening_z_mm':[8,14],'upper_opening_mm':[8,8],'upper_opening_z_mm':[119.5,127.5],'pockets_mm':[10.6,6,.8],'pocket_z_mm':pockets,'volume_mm3':vol,'triangles':len(faces),'euler_characteristic':chi,'closed_mesh':True,'status':'candidate: actual pad alignment and upper assembly not verified'}
Path('geometry.json').write_text(json.dumps(report,indent=2));print(report,flush=True)
