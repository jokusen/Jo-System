# SPDX-License-Identifier: EUPL-1.2
"""Experimental immutable inference-only RMSNorm constant folding."""
import torch
from types import MethodType
from beat_this.model.roformer import RMSNorm
def install(model):
    if model.training:raise ValueError("eval model required")
    cnt=0
    for m in model.modules():
        if isinstance(m,RMSNorm):
            if m.gamma.dtype!=torch.float32 or m.gamma.device.type!='cpu':raise ValueError('CPU float32 norm required')
            gain=(m.gamma.detach()*m.scale).contiguous()
            def forward(self,x,_gain=gain):
                return torch.nn.functional.normalize(x,dim=self.dim)*_gain
            m.forward=MethodType(forward,m);cnt+=1
    print('folded norms',cnt,flush=True)
