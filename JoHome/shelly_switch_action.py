# SPDX-License-Identifier: EUPL-1.2
"""Explicit single-output control for operator-classified ordinary Plug M Gen3.

The private general role must already be assigned by the operator. Other
roles (including unassigned) are never controllable here. No toggle, timers,
scheduler, role change, retry, or other RPC. A successful response alone does
not prove output state. Local reported identity is not authentication.
"""
import hashlib,json,secrets,time
from http.client import HTTPConnection,HTTPException
from JoHome.shelly_firmware_action import _selected
from JoHome.shelly_management import _identity,_methods,_schedule_settings
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant
from JoPower.shelly_local import _address,_ReadOnlyTransport

_MODEL="S3PL-30110EU"
_TTL=120
_MAX=65536
_METHODS={"Switch.Set","Switch.GetConfig","Schedule.List"}
_OTHER_OUTPUTS=("switch:","cover:","light:","rgb:","rgbw:","script:","bthomedevice:","bthomesensor:")


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).digest()


def _inspect(row):
    if row["role"]!="general":raise ValueError("protected role")
    t=_ReadOnlyTransport(row["address"],2.)
    info=t.call("Shelly.GetDeviceInfo");identity=_identity(info,row["device_id"])
    if identity is None or identity[:2]!=(3,_MODEL) or info.get("auth_en") is not False:raise ValueError("unsupported plug")
    if not _METHODS<=_methods(t):raise ValueError("required methods unavailable")
    status=t.call("Shelly.GetStatus");system=status.get("sys");switch=status.get("switch:0")
    if (type(system) is not dict or system.get("restart_required") is not False or type(switch) is not dict
            or type(switch.get("id")) is not int or switch["id"]!=0 or type(switch.get("output")) is not bool
            or any(k!="switch:0" and k.startswith(_OTHER_OUTPUTS) for k in status)
            or switch.get("errors",[])!=[] or switch.get("timer_started_at") is not None or switch.get("timer_duration") is not None):
        raise ValueError("output, automation or restart not qualified")
    config=t.call("Switch.GetConfig",0)
    if type(config.get("id")) is not int or config["id"]!=0 or config.get("auto_on") is not False or config.get("auto_off") is not False:
        raise ValueError("unknown or active auto timer")
    schedule=t.call("Schedule.List")
    if any(j["enabled"] for j in _schedule_settings(schedule)["jobs"]):raise ValueError("enabled schedule")
    second=t.call("Shelly.GetDeviceInfo")
    if _identity(second,row["device_id"])!=identity or second.get("auth_en") is not False:raise ValueError("identity changed")
    return identity,switch["output"],_digest([config,schedule])


def _set(row,on,before):
    host,port=_address(row["address"]);conn=HTTPConnection(host,port,timeout=3)
    body=json.dumps({"id":1,"method":"Switch.Set","params":{"id":0,"on":on}},separators=(",",":")).encode()
    try:
        conn.request("POST","/rpc",body=body,headers={"Accept":"application/json","Content-Type":"application/json","Connection":"close"})
        with conn.getresponse() as r:
            if r.status!=200 or r.length is not None and r.length>_MAX:raise OSError("switch RPC unsuccessful")
            raw=r.read(_MAX+1)
            if r.length not in (0,None) or len(raw)>_MAX:raise OSError("incomplete or oversized response")
        reply=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if (type(reply) is not dict or "error" in reply or type(reply.get("id")) is not int or reply["id"]!=1
                or ("src" in reply and reply["src"]!=row["device_id"])):raise ValueError("wrong response")
        result=reply.get("result") if "result" in reply and "params" not in reply else reply.get("params") if "params" in reply and "result" not in reply else None
        if type(result) is not dict or result.get("was_on") is not before:raise ValueError("prior output not confirmed")
    except HTTPException as e:raise OSError("switch transport failed") from e
    finally:conn.close()


class SwitchActions:
    """Serialized by the existing JoHome device-registry lock."""
    def __init__(self):self.pending=None

    def read(self,raw,slot,label,session,dependency_check):
        row=_selected(raw,slot,label)
        if row["role"]!="general" or dependency_check(row):raise ValueError("protected or dependent device")
        identity,output,settings=_inspect(row)
        if dependency_check(row):raise ValueError("device now dependent")
        proof=secrets.token_urlsafe(32)
        self.pending=(proof,session,time.monotonic()+_TTL,hashlib.sha256(raw).digest(),slot,label,identity,output,settings)
        return dict(state="read",registry_slot=slot,label=label,output=output,proof=proof,expires_in_seconds=_TTL,device_authenticated=False)

    def set(self,raw,slot,label,proof,on,load_safe,session,read_current,session_lock,still_authorized,dependency_check):
        if type(on) is not bool or load_safe is not True or type(proof) is not str or len(proof)>64:raise ValueError("explicit safe load and state required")
        p=self.pending
        if p is None or p[0]!=proof or p[1]!=session:raise ValueError("foreign or unknown confirmation")
        self.pending=None
        if time.monotonic()>=p[2] or hashlib.sha256(raw).digest()!=p[3] or (slot,label)!=p[4:6] or on is p[7]:raise ValueError("stale or unchanged request")
        row=_selected(raw,slot,label)
        if row["role"]!="general" or dependency_check(row):raise ValueError("protected or dependent device")
        identity,before,settings=_inspect(row)
        if (identity,before,settings)!=p[6:]:raise ValueError("device, output or configuration changed")
        base=dict(registry_slot=slot,label=label,requested_output=on,output=None,retry_automatic=False,device_authenticated=False)
        with session_lock:
            if not still_authorized() or time.monotonic()>=p[2] or read_current()!=raw or dependency_check(row):raise ValueError("session, registry or dependency changed")
            try:_set(row,on,before)
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        try:
            after_identity,output,after_settings=_inspect(row)
            if after_identity!=identity or after_settings!=settings or output is not on:return dict(base,state="verification_mismatch")
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        return dict(base,state="verified",output=output)
