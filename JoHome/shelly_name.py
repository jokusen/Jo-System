# SPDX-License-Identifier: EUPL-1.2
"""Explicit friendly name editing for the locally observed Shelly models.

Only Sys.SetConfig config.device.name; no hostname, discovery, network, power,
role, schedules or other fields. Device reported identity is not authentication.
No automatic retry, reboot or rollback. The configuration remains local.
"""
import copy,hashlib,json,secrets,time
from http.client import HTTPConnection,HTTPException
from JoHome.shelly_firmware_action import _selected
from JoHome.shelly_management import _identity,_methods
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant
from JoPower.shelly_local import _address,_ReadOnlyTransport

MODELS={(2,"SPEM-003CEBEU"),(2,"SPEM-003CEBEU63"),(3,"S3PL-30110EU")}
_TTL=120
_MAX=65536


def _name(value):
    if type(value) is not str or value!=value.strip() or not value or len(value.encode("utf-8"))>64 or not value.isprintable():
        raise ValueError("invalid friendly name")
    return value


def _rpc(address,name=None):
    host,port=_address(address);conn=HTTPConnection(host,port,timeout=3)
    try:
        headers={"Accept":"application/json","Connection":"close"}
        if name is None:conn.request("GET","/rpc/Sys.GetConfig",headers=headers)
        else:
            body=json.dumps({"id":1,"method":"Sys.SetConfig","params":{"config":{"device":{"name":name}}}},separators=(",",":")).encode()
            conn.request("POST","/rpc",body=body,headers={**headers,"Content-Type":"application/json"})
        with conn.getresponse() as r:
            if r.status!=200 or r.length is not None and r.length>_MAX:raise OSError("name RPC unsuccessful")
            raw=r.read(_MAX+1)
            if r.length not in (0,None) or len(raw)>_MAX:raise OSError("incomplete or oversized response")
        decoded=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if type(decoded) is not dict or "error" in decoded:raise ValueError("invalid name response")
        return decoded
    except HTTPException as e:raise OSError("name transport failed") from e
    finally:conn.close()


def _inspect(row,*,after=False):
    t=_ReadOnlyTransport(row["address"],2.)
    info=t.call("Shelly.GetDeviceInfo");ident=_identity(info,row["device_id"])
    if ident is None or ident[:2] not in MODELS or info.get("auth_en") is not False:raise ValueError("unsupported device")
    if not {"Sys.GetConfig","Sys.SetConfig"}<=_methods(t):raise ValueError("name methods unsupported")
    sys=t.call("Shelly.GetStatus").get("sys")
    if type(sys) is not dict or type(sys.get("restart_required")) is not bool or not after and sys["restart_required"]:
        raise ValueError("restart status unsafe")
    config=_rpc(row["address"]);dev=config.get("device");rev=config.get("cfg_rev")
    if type(dev) is not dict or "name" not in dev or type(rev) is not int or rev<0:raise ValueError("unknown device configuration")
    name=dev["name"]
    # Preserve the documented unset state, do not export raw system config.
    if name is not None:_name(name)
    second=t.call("Shelly.GetDeviceInfo")
    if _identity(second,row["device_id"])!=ident or second.get("auth_en") is not False:raise ValueError("identity changed")
    return ident,config,name,sys["restart_required"]


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).digest()


class NameActions:
    def __init__(self):self.pending=None

    def read(self,raw,slot,label,session):
        row=_selected(raw,slot,label);identity,config,name,_=_inspect(row)
        proof=secrets.token_urlsafe(32)
        self.pending=(proof,session,time.monotonic()+_TTL,hashlib.sha256(raw).digest(),slot,label,identity,_digest(config))
        return dict(state="read",registry_slot=slot,label=label,name=name,proof=proof,expires_in_seconds=_TTL,control_enabled=False)

    def set(self,raw,slot,label,proof,name,session,read_current,session_lock,still_authorized):
        name=_name(name)
        if type(proof) is not str or len(proof)>64:raise ValueError("invalid name confirmation")
        p=self.pending
        if p is None or p[0]!=proof or p[1]!=session:raise ValueError("unknown name confirmation")
        self.pending=None
        if time.monotonic()>=p[2] or hashlib.sha256(raw).digest()!=p[3] or (slot,label)!=p[4:6]:raise ValueError("stale name selection")
        row=_selected(raw,slot,label);identity,config,before,_=_inspect(row)
        if identity!=p[6] or _digest(config)!=p[7]:raise ValueError("device or existing configuration changed")
        base=dict(registry_slot=slot,label=label,control_enabled=False,reboot_requested=False,retry_automatic=False)
        if before==name:return dict(base,state="unchanged",name=name)
        expected=copy.deepcopy(config);expected["device"]["name"]=name;old_rev=expected.pop("cfg_rev")
        with session_lock:
            if not still_authorized() or time.monotonic()>=p[2] or read_current()!=raw:raise ValueError("session or registry changed")
            try:
                reply=_rpc(row["address"],name)
                if type(reply.get("id")) is not int or reply["id"]!=1 or ("src" in reply and reply["src"]!=row["device_id"]):raise ValueError("wrong identity")
                r=reply.get("result") if "result" in reply and "params" not in reply else reply.get("params") if "params" in reply and "result" not in reply else None
                if type(r) is not dict or type(r.get("restart_required")) is not bool:raise ValueError("unknown result")
                restart=r["restart_required"]
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        try:
            after_identity,actual,observed,restart_after=_inspect(row,after=True)
            after_rev=actual.pop("cfg_rev")
            if after_identity!=identity or after_rev<old_rev or _digest(actual)!=_digest(expected):return dict(base,state="verification_mismatch")
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        return dict(base,state="restart_required" if restart or restart_after else "verified",name=observed)
