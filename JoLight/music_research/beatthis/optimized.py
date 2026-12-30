# SPDX-License-Identifier: EUPL-1.2
"""Experimental algebraically equivalent single-frame inference.
No changes to weights, receptive field, event clock or output gates.
Only CPU float32, eval/inference mode. Bounded rotary tables.
"""
from types import MethodType
import torch
from torch.nn import functional as F
from beat_this.model.roformer import CausalConvBlock
from .incremental import IncrementalBeatThis

def conv_one(self,x):
    if x.shape[-1]!=1 or self.training or self.conv.padding[0]!=0 or self.conv.stride[1]!=1 or self.conv.dilation!=(1,1):
        raise ValueError("unsupported convolution")
    if self.time_cache is None:
        self.time_cache=torch.zeros((*x.shape[:-1],self.kernel_time-1),dtype=x.dtype,device=x.device)
        self.initialized=True
    xx=torch.cat((self.time_cache,x),-1)
    # The newest causal output uses precisely this unpadded window.
    y=F.conv2d(xx,self.conv.weight,self.conv.bias,self.conv.stride,(0,0),self.conv.dilation,self.conv.groups)
    self.time_cache=xx[...,1:].detach()
    return y

class BoundedRotary:
    def __init__(self):
        self.fixed={}
        self.last_offset=None
        self.last=None
    def rotate(self,m,t,seq_dim=None,offset=0,scale=None):
        dim=m.default_seq_dim if seq_dim is None else seq_dim
        if t.ndim!=4 or t.dtype!=torch.float32 or t.device.type!="cpu" or dim!=-2 or m.use_xpos or m.learned_freq or scale is not None:
            raise ValueError("unsupported rotary configuration")
        n=t.shape[-2]
        if n>1 and offset!=0:raise ValueError("unsupported frequency offset")
        if n==1 and offset!=0:
            pair=self.last if self.last_offset==offset else None
        else:pair=self.fixed.get(n)
        if pair is None:
            f=m.forward(m.get_seq_pos(n,t.device,t.dtype,offset),seq_len=n,offset=offset)
            pair=(f.cos(),f.sin())
            if n==1 and offset!=0:
                self.last_offset=offset;self.last=pair
            else:
                if n not in (1,8,16,32):raise ValueError("unexpected frequency length")
                self.fixed[n]=pair
        c,s=pair
        if t.shape[-1]!=c.shape[-1]:raise ValueError("unexpected head dimension")
        r=t.reshape(*t.shape[:-1],-1,2)
        half=torch.stack((-r[...,1],r[...,0]),dim=-1).reshape_as(t)
        return t*c+half*s

def configure(model,mode):
    """Install on an isolated model only; returns restoration callback."""
    old=[]
    if "conv" in mode:
        for m in model.modules():
            if isinstance(m,CausalConvBlock):
                old.append((m,"streaming_forward",m.streaming_forward))
                m.streaming_forward=MethodType(conv_one,m)
    if "rope" in mode:
        for m in model.modules():
            if hasattr(m,"rotate_queries_or_keys"):
                table=BoundedRotary()
                old.append((m,"rotate_queries_or_keys",m.rotate_queries_or_keys))
                m.rotate_queries_or_keys=MethodType(table.rotate,m)
    def restore():
        for m,name,method in reversed(old):setattr(m,name,method)
    return restore

class OptimizedBeatThis(IncrementalBeatThis):
    def __init__(self,model):
        if model.training or any(p.dtype!=torch.float32 or p.device.type!="cpu" for p in model.parameters()):
            raise ValueError("CPU float32 eval model required")
        self.restore=configure(model,"conv+rope")
        try:super().__init__(model)
        except BaseException:
            self.restore()
            raise
