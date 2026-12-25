from __future__ import annotations
import math
from .collision import first_beam_hit


def find_clear_target(room, origin, desired_xy, zone, *, max_radius: float=1.5):
    """Return (xy, hit, changed). Search the nearest free point inside the semantic target zone."""
    desired=(float(desired_xy[0]),float(desired_xy[1]),0.0)
    hit=first_beam_hit(room,origin,desired)
    if hit is None:return (desired_xy,None,False)
    xmargin=min(.20,zone.width*.06); ymargin=min(.20,zone.depth*.06)
    xmin,xmax=zone.x+xmargin,zone.x+zone.width-xmargin; ymin,ymax=zone.y+ymargin,zone.y+zone.depth-ymargin
    candidates=[]
    for r in (.20,.35,.50,.70,.95,1.20,max_radius):
        if r>max_radius+1e-9: continue
        for k in range(16):
            a=2*math.pi*k/16
            x=max(xmin,min(xmax,desired_xy[0]+math.cos(a)*r)); y=max(ymin,min(ymax,desired_xy[1]+math.sin(a)*r))
            d=math.hypot(x-desired_xy[0],y-desired_xy[1])
            if d<.05 or d>max_radius+1e-9:continue
            if first_beam_hit(room,origin,(x,y,0.0)) is None:
                # Prefer the smallest correction, then points away from zone edges.
                edge=min(x-xmin,xmax-x,y-ymin,ymax-y)
                candidates.append((d-.03*edge,x,y))
        if candidates:break
    if not candidates:return (desired_xy,hit,False)
    _,x,y=min(candidates)
    return ((x,y),hit,True)
