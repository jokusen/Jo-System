# SPDX-License-Identifier: EUPL-1.2
"""Local Beat This! Live CPU inference loader, adapted from the original probe.

No automatic model downloads or upstream checkpoint loader. Trusted expected
digest supplied independently by the caller; weights-only deserialization of
the exact verified bytes. Not a general untrusted checkpoint sandbox.
"""
import hashlib
import inspect
import io
from pathlib import Path, PosixPath
import re
import torch
from beat_this.model.beat_tracker import BeatThis

MAX_CHECKPOINT_BYTES=128*1024*1024
UPSTREAM_REVISION="353065f154b50442b1bddfa5c020a40f0e64c564"
# PyTorch 2.7.1 registers these tensor types by default during model import.
# Do not silently accept user-supplied additional constructor allowlists.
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


def load(path,expected_sha256):
    if type(expected_sha256) is not str or not re.fullmatch(r"[a-f0-9]{64}",expected_sha256):
        raise ValueError("trusted checkpoint SHA-256 required")
    with Path(path).open("rb") as f:
        raw=f.read(MAX_CHECKPOINT_BYTES+1)
    if not raw or len(raw)>MAX_CHECKPOINT_BYTES or hashlib.sha256(raw).hexdigest()!=expected_sha256:
        raise ValueError("checkpoint size or digest")
    for value in torch.serialization.get_safe_globals():
        if value is PosixPath:continue
        name=f"{getattr(value,'__module__','')}.{getattr(value,'__qualname__','')}"
        if name not in TORCH_DEFAULT_GLOBALS:
            raise ValueError("unexpected global deserializer configuration")
    source=io.BytesIO(raw)
    unknown=set(torch.serialization.get_unsafe_globals_in_checkpoint(source))
    if unknown-{"pathlib.PosixPath"}:
        raise ValueError("unapproved checkpoint metadata types")
    source.seek(0)
    # PosixPath constructs a value only; checkpoint paths are never followed.
    with torch.serialization.safe_globals([PosixPath]):
        checkpoint=torch.load(source,map_location="cpu",weights_only=True)
    if type(checkpoint) is not dict or type(checkpoint.get("hyper_parameters")) is not dict:
        raise ValueError("checkpoint metadata")
    hparams=checkpoint["hyper_parameters"]
    args={k:v for k,v in hparams.items() if k in inspect.signature(BeatThis).parameters}
    if (args.get("causal_convolution") is not True or args.get("causal_transformer") is not True
            or args.get("transformer_dim")!=128 or args.get("sw_attention_window_size")!=256
            or hparams.get("label_shift")!=-3):
        raise ValueError("unsupported zero-model architecture")
    # Avoid accidental allocation from unsupported dimensions before constructing.
    for key,default,choices in (("spect_dim",128,(128,)),("stem_dim",32,(16,32)),
                                ("n_layers",6,tuple(range(1,13))),
                                ("ff_mult",4,(1,2,4,8)),("head_dim",32,(16,32,64))):
        v=args.get(key,default)
        if type(v) is not int or v not in choices:
            raise ValueError("unsupported model dimension")
    if args.get("partial_transformers",True) is not True:
        raise ValueError("partial transformer required")
    state=checkpoint.get("state_dict")
    if (not isinstance(state,dict) or not 0<len(state)<2000 or
            not all(type(k) is str and k.startswith("model.") and isinstance(v,torch.Tensor)
                    and v.device.type=="cpu" for k,v in state.items())):
        raise ValueError("checkpoint state")
    model=BeatThis(**args)
    model.load_state_dict({k.removeprefix("model."):v for k,v in state.items()},strict=True)
    model.eval()
    return model
