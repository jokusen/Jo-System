# SPDX-License-Identifier: EUPL-1.2
"""Experimental single-frame inference using the existing BeatThis weights.
No device access. Exact causal attention window (inclusive 512 previous frames).
"""
import torch
from torch.nn import functional as F
from einops import rearrange
from beat_this.model.roformer import CausalConvBlock

class RingAttention:
    def __init__(self, module):
        self.m=module; self.k=None; self.v=None; self.count=0
        self.capacity=int(module.sw_attention_window_size)+1
        if self.capacity not in (257,513) or module.attend.causal_transformer is not True:
            raise ValueError("unsupported causal attention")
    def step(self,x,pos):
        m=self.m
        if x.shape[1]!=1 or pos!=self.count:
            raise ValueError("noncontiguous attention frame")
        x=m.norm(x)
        q,k,v=rearrange(m.to_qkv(x),"b n (qkv h d) -> qkv b h n d",qkv=3,h=m.heads).contiguous()
        if m.rotary_embed is not None:
            q=m.rotary_embed.rotate_queries_or_keys(q,offset=pos)
            k=m.rotary_embed.rotate_queries_or_keys(k,offset=pos)
        if self.k is None:
            shape=(*k.shape[:2],self.capacity,k.shape[-1])
            self.k=torch.empty(shape,dtype=k.dtype,device=k.device); self.v=torch.empty_like(self.k)
        slot=pos%self.capacity
        self.k[:,:,slot:slot+1].copy_(k); self.v[:,:,slot:slot+1].copy_(v)
        self.count+=1
        n=min(self.capacity,self.count)
        # Ordering of K/V pairs is irrelevant for a single query with all
        # retained positions allowed. Each key already has its own rotary phase.
        out=F.scaled_dot_product_attention(q,self.k[:,:,:n],self.v[:,:,:n],dropout_p=0.,is_causal=False)
        if m.to_gates is not None:
            out=out*rearrange(m.to_gates(x),"b n h -> b h n 1").sigmoid()
        return m.to_out(rearrange(out,"b h n d -> b n (h d)"))

class IncrementalBeatThis:
    def __init__(self,model):
        if model.training or any(p.dtype!=torch.float32 or p.device.type!="cpu" for p in model.parameters()):
            raise ValueError("CPU float32 eval model required")
        self.model=model; self.reset()
    def reset(self):
        self.pos=0
        self.front=[RingAttention(b.partial.attnT) for b in self.model.frontend.blocks]
        self.main=[RingAttention(a) for a,_ in self.model.transformer_blocks.layers]
        for m in self.model.modules():
            if isinstance(m,CausalConvBlock):
                m.streaming=True; m.initialized=False; m.time_cache=None
        # Shared rotary embedding is used in frequency and time attention.
        # Avoid offset cache interactions across axes; compute correct phase.
        for m in self.model.modules():
            if hasattr(m,"cache_if_possible") and hasattr(m,"rotate_queries_or_keys"):
                m.cache_if_possible=False
    def step(self,x):
        if (not isinstance(x,torch.Tensor) or x.shape!=(1,1,128) or x.dtype!=torch.float32
                or x.device.type!="cpu" or self.model.training or not torch.isfinite(x).all()):
            self.reset(); raise ValueError("invalid input; state cleared")
        m=self.model; pos=self.pos
        x=m.frontend.stem(x)
        for block,cache in zip(m.frontend.blocks,self.front):
            b=block.partial
            x=rearrange(x,"b c f t -> (b t) f c")
            x=x+b.attnF(x); x=x+b.ffF(x)
            x=rearrange(x,"(b t) f c -> (b f) t c",b=1)
            x=x+cache.step(x,pos); x=x+b.ffT(x)
            x=rearrange(x,"(b f) t c -> b c f t",b=1)
            x=block.activation(block.norm(block.conv2d(x)))
        x=m.frontend.linear(m.frontend.concat(x))
        for (a,ff),cache in zip(m.transformer_blocks.layers,self.main):
            x=x+cache.step(x,pos); x=x+ff(x)
        x=m.task_heads(m.transformer_blocks.norm(x)); self.pos+=1
        return x
    def cache_bytes(self):
        return sum(a.k.numel()*a.k.element_size()*2 for a in self.front+self.main if a.k is not None)
