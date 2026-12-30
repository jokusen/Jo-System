# SPDX-License-Identifier: EUPL-1.2
"""Original optional key and MusicFM inference adapters.

Explicit trusted local checkpoint and digest only. No model downloads, generic
exec loader, or redistribution of the independently licensed model weights.
"""
from pathlib import Path
import hashlib
import math
import os
import re
import stat

import numpy as np
import torch

# Known default tensor constructors registered by the tested torch 2.7.1
# process. Do not silently use user-added arbitrary globals.
TORCH_DEFAULT_GLOBALS={
    "torch.distributed.tensor.placement_types.Replicate",
    "torch.distributed.tensor.placement_types.Partial",
    "torch.distributed.tensor.placement_types.Shard",
    "torch.distributed.tensor.DTensor",
    "torch.distributed.tensor._dtensor_spec.DTensorSpec",
    "torch.distributed.tensor._dtensor_spec.TensorMeta",
    "torch.distributed.device_mesh.DeviceMesh",
    "torch._dynamo.decorators._DimRange",
    "torch.nested._internal.nested_tensor.NestedTensor",
    "torch.nested._internal.nested_tensor._rebuild_njt",
}
KEY_LIMIT=64*1024*1024
MUSICFM_LIMIT=2*1024*1024*1024
RENAMES={
    "conformer.pos_conv_embed.conv.weight_g":"conformer.pos_conv_embed.conv.parametrizations.weight.original0",
    "conformer.pos_conv_embed.conv.weight_v":"conformer.pos_conv_embed.conv.parametrizations.weight.original1",
}


def _identity(f):
    st=os.fstat(f.fileno())
    if not stat.S_ISREG(st.st_mode):raise ValueError("regular checkpoint required")
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


def _checkpoint(path,digest,maximum,*,numpy_metadata=False):
    """Trusted, read-only local file contract; not an untrusted-model sandbox.

    Hash and deserialize from the same open descriptor, then verify its
    identity/version. The owner must prevent concurrent checkpoint edits.
    The large MusicFM file is streamed, not copied into a second RAM buffer.
    """
    if type(digest) is not str or not re.fullmatch(r"[a-f0-9]{64}",digest):
        raise ValueError("trusted SHA-256 required")
    fd=os.open(Path(path),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        before=_identity(f)
        if not 0<before[2]<=maximum or hashlib.file_digest(f,"sha256").hexdigest()!=digest or _identity(f)!=before:
            raise ValueError("checkpoint size or digest")
        for value in torch.serialization.get_safe_globals():
            name=f"{getattr(value,'__module__','')}.{getattr(value,'__qualname__','')}"
            if name not in TORCH_DEFAULT_GLOBALS:
                raise ValueError("unexpected deserializer allowlist")
        f.seek(0)
        unknown=set(torch.serialization.get_unsafe_globals_in_checkpoint(f))
        allowed={"numpy.core.multiarray.scalar","numpy._core.multiarray.scalar","numpy.dtype"} if numpy_metadata else set()
        if unknown-allowed:raise ValueError("unsupported checkpoint globals")
        f.seek(0)
        if numpy_metadata:
            values=[np._core.multiarray.scalar,np.dtype,*[type(np.dtype(t)) for t in (np.float32,np.float64,np.int64,np.int32)]]
            # Older checkpoints contain the old NumPy module name.
            values.append((np._core.multiarray.scalar,"numpy.core.multiarray.scalar"))
            with torch.serialization.safe_globals(values):
                result=torch.load(f,map_location="cpu",weights_only=True)
        else:
            result=torch.load(f,map_location="cpu",weights_only=True)
        if _identity(f)!=before:raise ValueError("checkpoint changed")
    if not isinstance(result,dict):raise ValueError("checkpoint structure")
    return result


def _valid_tensors(state,max_keys,prefixes):
    if (not isinstance(state,dict) or not 0<len(state)<max_keys
            or not all(type(key) is str and key.startswith(prefixes) and isinstance(v,torch.Tensor)
                       and v.device.type=="cpu" and torch.isfinite(v).all() for key,v in state.items())):
        raise ValueError("invalid state tensors")


def load_skey_research(path,digest,*,noncommercial_research=False):
    """Deezer-provided S-KEY weights: noncommercial research only.

    The explicit opt-in represents the caller's applicable license situation,
    not a license grant. The MIT code and pretrained weight terms differ.
    """
    if noncommercial_research is not True:
        raise ValueError("S-KEY pretrained weights require noncommercial research")
    from skey.key_detection import load_model_components,key_map
    ckpt=_checkpoint(path,digest,KEY_LIMIT,numpy_metadata=True)
    if not isinstance(ckpt.get("audio"),dict) or ckpt["audio"].get("sr")!=22050:
        raise ValueError("unsupported key sample rate")
    state=ckpt.get("stone")
    _valid_tensors(state,1000,("hcqt.","chromanet."))
    hcqt,net,crop=load_model_components(ckpt,torch.device("cpu"))
    hcqt.eval();net.eval()

    @torch.inference_mode()
    def infer(q):
        if not isinstance(q,np.ndarray) or q.shape!=(1,1,330750) or q.dtype!=np.float32 or not np.isfinite(q).all():
            raise ValueError("15-second key input required")
        p=net(crop(hcqt(torch.from_numpy(np.ascontiguousarray(q))),torch.zeros(1)))
        if p.shape!=(1,24) or not torch.isfinite(p).all() or bool((p<0).any()) or abs(float(p.sum())-1)>1e-4:
            raise ValueError("invalid key probabilities")
        return p.detach().cpu().numpy()

    return infer,tuple(key_map[i] for i in range(24))


def _apply_musicfm_state(model,ckpt):
    state=ckpt.get("state_dict")
    _valid_tensors(state,10000,("model.",))
    state={k.removeprefix("model."):v for k,v in state.items()}
    expected=model.state_dict()
    extra=set(state)-set(expected);missing=set(expected)-set(state)
    if extra or missing:
        if extra!=set(RENAMES) or missing!=set(RENAMES.values()):
            raise ValueError("unexpected MusicFM state keys")
        for old,new in RENAMES.items():
            state[new]=state.pop(old)
    if not all(v.shape==expected[k].shape and v.dtype==expected[k].dtype for k,v in state.items()):
        raise ValueError("MusicFM state shape or dtype")
    model.load_state_dict(state,strict=True)
    model.eval()
    return model


def load_musicfm_state(model,path,digest):
    """Verified checkpoint for an explicitly constructed offline MusicFM model."""
    return _apply_musicfm_state(model,_checkpoint(path,digest,MUSICFM_LIMIT))


def musicfm_callback(model):
    @torch.inference_mode()
    def infer(q):
        if not isinstance(q,np.ndarray) or q.shape!=(1,96000) or q.dtype!=np.float32 or not np.isfinite(q).all():
            raise ValueError("four-second context input required")
        value=model.get_latent(torch.from_numpy(np.ascontiguousarray(q)))
        if value.shape!=(1,100,1024) or not torch.isfinite(value).all():
            raise ValueError("invalid context embedding")
        return value.detach().cpu().numpy()
    return infer


def load_musicfm(path,digest,*,stats,config):
    # The published source patch removes default online/model loading and adds
    # config_path. Unpatched upstream is not a supported constructor.
    from musicfm.model.musicfm_25hz import MusicFM25Hz
    ckpt=_checkpoint(path,digest,MUSICFM_LIMIT)
    model=MusicFM25Hz(stat_path=str(stats),config_path=str(config),model_path=None).eval()
    _apply_musicfm_state(model,ckpt)
    return musicfm_callback(model)
