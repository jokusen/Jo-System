# SPDX-License-Identifier: EUPL-1.2
"""Bounded float32 rotary tables, algebraically same as existing single-position cache."""
from types import MethodType
import torch
from .optimized import BoundedRotary
class ChunkRotary(BoundedRotary):
    size=128
    def __init__(self):
        super().__init__();self.chunk_start=None;self.chunk=None
    def rotate(self,m,t,seq_dim=None,offset=0,scale=None):
        dim=m.default_seq_dim if seq_dim is None else seq_dim
        if t.ndim!=4 or t.dtype!=torch.float32 or t.device.type!='cpu' or dim!=-2 or m.use_xpos or m.learned_freq or scale is not None:
            raise ValueError('unsupported rotary configuration')
        if t.shape[-2]!=1 or offset==0:return super().rotate(m,t,seq_dim,offset,scale)
        if type(offset) is not int or offset<0:raise ValueError('offset')
        start=offset//self.size*self.size
        if self.chunk_start!=start:
            f=m.forward(m.get_seq_pos(self.size,t.device,t.dtype,start),seq_len=self.size,offset=start)
            self.chunk=(f.cos(),f.sin());self.chunk_start=start
        i=offset-start;c,s=(v[i:i+1] for v in self.chunk)
        if t.shape[-1]!=c.shape[-1]:raise ValueError('head dimension')
        r=t.reshape(*t.shape[:-1],-1,2)
        half=torch.stack((-r[...,1],r[...,0]),dim=-1).reshape_as(t)
        return t*c+half*s
def install(model):
    count=0
    for m in model.modules():
        if hasattr(m,'rotate_queries_or_keys'):
            m.rotate_queries_or_keys=MethodType(ChunkRotary().rotate,m);count+=1
    print('bounded rotary tables',count,flush=True)
