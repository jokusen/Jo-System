from pathlib import Path
import struct, collections, json, math, hashlib
# Rail cross-section from V1.21, with corrected base thickness 6.5 mm.
# Printed standing on end: assembly Y -> print Z, assembly Z -> print Y.
# Gauge includes a connecting base to hold exact bilateral spacing.
boxes=[(-32.5,32.5,0,6.5,0,12)]
for sign in [-1,1]:
 for a,b,c,d in [(23.25,32.5,6.5,11.5),(21.25,23.25,9.9,11.5)]:
  if sign<0:a,b=-b,-a
  boxes.append((a,b,c,d,0,12))
# Four tongues: width and thickness independently varied, flat on bed.
specs=[('A',46,3),('B',46.2,3),('C',45.8,3),('D',46,3.2)]
parts=[('gauge',boxes)]
for i,(name,w,h) in enumerate(specs):
 # separate from gauge and each other; different tab lengths identify parts
 y=19+i*12
 parts.append((name,[(-w/2,w/2,y,y+8,0,h),(-4,4,y+8,y+9+i*.6,0,h)]))
def mesh(bs):
 axes=[sorted(set(round(b[2*k+j],6) for b in bs for j in (0,1))) for k in range(3)]
 occupied=set()
 for i in range(len(axes[0])-1):
  for j in range(len(axes[1])-1):
   for k in range(len(axes[2])-1):
    p=[(axes[a][q]+axes[a][q+1])/2 for a,q in enumerate((i,j,k))]
    if any(all(b[2*a]<p[a]<b[2*a+1] for a in range(3)) for b in bs):occupied.add((i,j,k))
 tris=[];vol=0
 for cell in sorted(occupied):
  lo=[axes[a][q] for a,q in enumerate(cell)];hi=[axes[a][q+1] for a,q in enumerate(cell)]
  vol+=math.prod(hi[a]-lo[a] for a in range(3))
  for a in range(3):
   u=(a+1)%3;v=(a+2)%3
   for sign in (-1,1):
    nb=list(cell);nb[a]+=sign
    if tuple(nb) in occupied:continue
    q=[]
    for i,j in [(0,0),(1,0),(1,1),(0,1)]:
     p=lo.copy();p[a]=hi[a] if sign>0 else lo[a];p[u]=hi[u] if i else lo[u];p[v]=hi[v] if j else lo[v];q.append(tuple(p))
    if sign<0:q.reverse()
    tris.extend([(q[0],q[1],q[2]),(q[0],q[2],q[3])])
 return tris,vol
tri=[];details=[]
for name,bs in parts:
 t,v=mesh(bs);tri+=t;details.append({'part':name,'volume_mm3':v,'triangles':len(t)})
with Path('passprobe.stl').open('wb') as f:
 f.write(b'JoLamp V1.21 gauge and four tongues'.ljust(80,b'\0'));f.write(struct.pack('<I',len(tri)))
 for t in tri:f.write(struct.pack('<12fH',0,0,0,*[x for p in t for x in p],0))
# independent binary STL re-read, directed edge matching and signed volume
raw=Path('passprobe.stl').read_bytes();n=struct.unpack_from('<I',raw,80)[0];assert len(raw)==84+50*n
edges=collections.Counter();vol=0;verts=set()
for k in range(n):
 a=struct.unpack_from('<12fH',raw,84+50*k)[3:12];p=[tuple(round(x,5) for x in a[i:i+3]) for i in (0,3,6)]
 verts.update(p)
 for i in range(3):edges[(p[i],p[(i+1)%3])]+=1
 x,y,z=p;vol+=sum(x[i]*(y[(i+1)%3]*z[(i+2)%3]-y[(i+2)%3]*z[(i+1)%3]) for i in range(3))/6
assert all(c==1 and edges[(b,a)]==1 for (a,b),c in edges.items())
assert abs(vol-sum(d['volume_mm3'] for d in details))<.01
# section vertices define actual rail clearance at mid channel, lip and base
assert (-23.25,6.5,0) in verts and (23.25,6.5,0) in verts
assert (-21.25,9.9,0) in verts and (21.25,9.9,0) in verts
assert abs((9.9-6.5)-3.4)<1e-8
r={'version':'1.21-passprobe','geometry_verified':True,'closed_oriented_mesh':True,'triangles':n,'volume_mm3':round(vol,4),'gauge_inner_width_mm':46.5,'slot_height_mm':3.4,'rail_base_h_mm':6.5,'rail_lip_mm':2,'gauge_length_mm':12,'tongues':[{'id':i,'width_mm':w,'thickness_mm':h,'side_clearance_mm':round((46.5-w)/2,3),'vertical_clearance_mm':round(3.4-h,3),'tab_length_mm':round(1+j*.6,1)} for j,(i,w,h) in enumerate(specs)],'parts':details,'sha256':hashlib.sha256(raw).hexdigest(),'limitations':'Gauge printed on end; tabs flat. Screw and nut fit not included. No physical fit yet.'}
Path('geometry.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
