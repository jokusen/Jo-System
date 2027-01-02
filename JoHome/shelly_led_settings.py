# SPDX-License-Identifier: EUPL-1.2
"""Narrow visual configuration adapter for Shelly Plug M Gen3.

Only the device indicator's mode/night settings; no relay, controls, WiFi,
BLE, schedules or firmware changes. One selected device, explicit one-use
confirmation and readback. No automatically attempted restart or rollback.
"""
import copy,hashlib,json,re,secrets,time
from http.client import HTTPConnection,HTTPException
from JoHome.shelly_firmware_action import _selected
from JoHome.shelly_management import _identity,_methods
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant
from JoPower.shelly_local import _address,_ReadOnlyTransport

_MODEL="S3PL-30110EU"
_MODES={"power","switch","off"}
_TTL=120
_MAX=65536
_CLOCK=re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z")


def _night(value,*,from_device=False):
    if type(value) is not dict or set(value)!={"enable","brightness","active_between"} or type(value["enable"]) is not bool:
        raise ValueError("invalid night mode")
    brightness=value["brightness"]
    if from_device and type(brightness) is float and brightness.is_integer():brightness=int(brightness)
    window=value["active_between"]
    if type(brightness) is not int or not 0<=brightness<=100 or type(window) is not list:
        raise ValueError("invalid night mode")
    if window or value["enable"]:
        if len(window)!=2 or any(type(t) is not str or not _CLOCK.fullmatch(t) for t in window) or window[0]==window[1]:
            raise ValueError("invalid night mode window")
    return dict(enable=value["enable"],brightness=brightness,active_between=window)


def _settings(config):
    leds=config.get("leds")
    if type(leds) is not dict or type(leds.get("mode")) is not str or leds["mode"] not in _MODES:raise ValueError("invalid LED mode")
    night=leds.get("night_mode")
    if type(night) is not dict:raise ValueError("missing night mode")
    return dict(mode=leds["mode"],night_mode=_night({k:night.get(k) for k in ("enable","brightness","active_between")},from_device=True))


def _rpc(address,namespace,*,leds=None):
    if namespace not in ("PLUGS_UI","plugs_ui"):raise ValueError("unsupported LED namespace")
    host,port=_address(address);conn=HTTPConnection(host,port,timeout=3)
    try:
        headers={"Accept":"application/json","Connection":"close"}
        if leds is None:conn.request("GET","/rpc/"+namespace+".GetConfig",headers=headers)
        else:
            body=json.dumps({"id":1,"method":namespace+".SetConfig","params":{"config":{"leds":leds}}},separators=(",",":")).encode()
            conn.request("POST","/rpc",body=body,headers={**headers,"Content-Type":"application/json"})
        with conn.getresponse() as r:
            if r.status!=200 or r.length is not None and r.length>_MAX:raise OSError("LED RPC unsuccessful")
            raw=r.read(_MAX+1)
            if r.length not in (0,None) or len(raw)>_MAX:raise OSError("incomplete or oversized response")
        decoded=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if type(decoded) is not dict or "error" in decoded:raise ValueError("invalid LED response")
        return decoded
    except HTTPException as e:raise OSError("LED transport failed") from e
    finally:conn.close()


def _inspect(row):
    t=_ReadOnlyTransport(row["address"],2.)
    info=t.call("Shelly.GetDeviceInfo");ident=_identity(info,row["device_id"])
    if ident is None or ident[:2]!=(3,_MODEL) or info.get("auth_en") is not False:raise ValueError("unsupported LED adapter")
    methods=_methods(t)
    namespace=next((ns for ns in ("PLUGS_UI","plugs_ui") if {ns+".GetConfig",ns+".SetConfig"}<=methods),None)
    if namespace is None:raise ValueError("LED methods not supported")
    config=_rpc(row["address"],namespace);settings=_settings(config)
    second=t.call("Shelly.GetDeviceInfo")
    if _identity(second,row["device_id"])!=ident or second.get("auth_en") is not False:raise ValueError("identity changed")
    return (ident,namespace),config,settings


def _digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).digest()


class LedActions:
    def __init__(self):self.pending=None

    def read(self,raw,slot,label,session):
        row=_selected(raw,slot,label);identity,config,settings=_inspect(row)
        proof=secrets.token_urlsafe(32)
        self.pending=(proof,session,time.monotonic()+_TTL,hashlib.sha256(raw).digest(),slot,label,identity,_digest(config))
        return dict(state="read",registry_slot=slot,label=label,**settings,proof=proof,expires_in_seconds=_TTL,control_enabled=False)

    def set(self,raw,slot,label,proof,mode,night_mode,session,read_current,session_lock,still_authorized):
        if type(mode) is not str or mode not in _MODES or type(proof) is not str or len(proof)>64:raise ValueError("invalid visual selection")
        leds=dict(mode=mode,night_mode=_night(night_mode))
        p=self.pending
        if p is None or p[0]!=proof or p[1]!=session:raise ValueError("unknown visual confirmation")
        self.pending=None
        if time.monotonic()>=p[2] or hashlib.sha256(raw).digest()!=p[3] or (slot,label)!=p[4:6]:raise ValueError("stale visual selection")
        row=_selected(raw,slot,label);identity,config,before=_inspect(row)
        if identity!=p[6] or _digest(config)!=p[7]:raise ValueError("device or existing configuration changed")
        base=dict(registry_slot=slot,label=label,control_enabled=False,reboot_requested=False,retry_automatic=False)
        if before==leds:return dict(base,state="unchanged",**before)
        expected=copy.deepcopy(config);expected["leds"]["mode"]=mode;expected["leds"]["night_mode"].update(leds["night_mode"])
        with session_lock:
            if not still_authorized() or time.monotonic()>=p[2] or read_current()!=raw:raise ValueError("session or registry changed")
            try:
                reply=_rpc(row["address"],identity[1],leds=leds)
                if type(reply.get("id")) is not int or reply["id"]!=1 or ("src" in reply and reply["src"]!=row["device_id"]):raise ValueError("unexpected response identity")
                r=reply.get("result") if "result" in reply and "params" not in reply else reply.get("params") if "params" in reply and "result" not in reply else None
                if type(r) is not dict or type(r.get("restart_required")) is not bool:raise ValueError("unknown result")
                restart=r["restart_required"]
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        try:
            after_identity,after,settings=_inspect(row)
            # Only normalize selected documented numeric/window fields; retain exact comparison for all other config.
            after["leds"]["mode"]=settings["mode"];after["leds"]["night_mode"].update(settings["night_mode"])
            if after_identity!=identity or _digest(after)!=_digest(expected):return dict(base,state="verification_mismatch")
        except (OSError,ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="outcome_unknown")
        return dict(base,state="restart_required" if restart else "verified",**settings)
