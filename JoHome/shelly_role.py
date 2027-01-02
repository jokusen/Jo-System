# SPDX-License-Identifier: EUPL-1.2
"""Promote only an unassigned ordinary plug, never existing protected roles.

The operator explicitly owns the load/dependency classification; read-only
identity/current component checks and known BLE mapping are additional gates.
The sole effect is a private registry role field. No device write, no actual
switch or firmware permission, and not a discovery of every external use.
"""
import hashlib,json,os,re,secrets,stat,time
from urllib.parse import urlsplit
from JoHome.shelly_firmware_action import _selected
from JoHome.shelly_management import validate_registry,_identity,_methods
from JoHome.shelly_enrollment import replace_registry
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant,_validate_config
from JoPower.shelly_local import _address,_ReadOnlyTransport

_TTL=120


def read_meter_config(path):
    if path is None:return None
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        a=os.fstat(stream.fileno())
        if (not stat.S_ISREG(a.st_mode) or a.st_uid!=os.getuid() or a.st_mode&0o002
                or a.st_mode&0o020 and a.st_gid!=os.getgid() or a.st_size>16384):
            raise ValueError("unsafe meter configuration")
        raw=stream.read(16385);b=os.fstat(stream.fileno())
    if len(raw)>16384 or (a.st_dev,a.st_ino,a.st_size,a.st_mtime_ns,a.st_ctime_ns)!=(b.st_dev,b.st_ino,b.st_size,b.st_mtime_ns,b.st_ctime_ns):
        raise ValueError("meter configuration changed")
    return raw


def _meter_conflict(raw,row):
    if raw is None:return False
    data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
    if type(data) is not dict or type(data.get("format_version")) is not int or data["format_version"]!=1 or type(data.get("sources")) is not list or len(data["sources"])>128:
        raise ValueError("invalid meter configuration")
    for item in data["sources"]:
        if type(item) is not dict or type(item.get("backend")) is not str:raise ValueError("invalid meter entry")
        if not item["backend"].startswith("shelly_"):continue
        if type(item.get("base_url")) is not str or type(item.get("device_id")) is not str:raise ValueError("meter identity unknown")
        url=urlsplit(item["base_url"])
        if url.scheme not in ("http","https") or url.username is not None or url.password is not None or url.query or url.fragment or url.path not in ("","/") or url.hostname is None:
            raise ValueError("invalid local meter address")
        ident=item["device_id"].casefold()
        if ident==row["device_id"].casefold():return True
        try:
            host,_=_address(url.hostname+(":"+str(url.port) if url.port is not None else ""))
        except ValueError:
            # Existing local meter mappings may use the exact device-ID as
            # their mDNS/FritzBox hostname. Bind by configured identity, not
            # by a DNS lookup (which would not prove the device identity).
            # Other hostnames remain unresolved and fail closed.
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",ident) or url.hostname not in (ident+".local",ident+".fritz.box"):
                raise
            continue
        if host==_address(row["address"])[0]:return True
    return False


def dependency_conflict(row,relay_raw,meter_raw):
    """Known current BLE or JoPower dependency, irrespective of registry role."""
    if relay_raw is not None:
        gateways=_validate_config(json.loads(relay_raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant))
        if _address(row["address"])[0] in {host for host,_ in gateways}:return True
    return _meter_conflict(meter_raw,row)


def _inspect(raw,relay_raw,meter_raw,slot,label):
    row=_selected(raw,slot,label)
    if row["role"]!="unassigned":raise ValueError("only unassigned devices")
    if dependency_conflict(row,relay_raw,meter_raw):raise ValueError("configured dependency")
    t=_ReadOnlyTransport(row["address"],2.)
    info=t.call("Shelly.GetDeviceInfo");first=_identity(info,row["device_id"])
    if first is None or first[:2]!=(3,"S3PL-30110EU") or info.get("auth_en") is not False:raise ValueError("unsupported plug")
    if not {"Switch.Set","Switch.GetConfig","Schedule.List"}<=_methods(t):raise ValueError("switch methods unknown")
    state=t.call("Shelly.GetStatus");switch=state.get("switch:0")
    if (type(switch) is not dict or type(switch.get("id")) is not int or switch["id"]!=0 or type(switch.get("output")) is not bool
        or any(k!="switch:0" and k.startswith(("switch:","cover:","light:","rgb:","rgbw:","em:","script:","bthomedevice:","bthomesensor:")) for k in state)):
        raise ValueError("not a supported ordinary plug")
    second=t.call("Shelly.GetDeviceInfo")
    if _identity(second,row["device_id"])!=first or second.get("auth_en") is not False:raise ValueError("identity changed")
    return first


class RoleActions:
    def __init__(self):self.pending=None

    def preview(self,raw,relay_raw,meter_raw,slot,label,session):
        identity=_inspect(raw,relay_raw,meter_raw,slot,label);proof=secrets.token_urlsafe(32)
        self.pending=(proof,session,time.monotonic()+_TTL,hashlib.sha256(raw).digest(),relay_raw,meter_raw,slot,label,identity)
        return dict(state="candidate",registry_slot=slot,label=label,role="unassigned",proof=proof,expires_in_seconds=_TTL,control_enabled=False)

    def promote(self,path,raw,relay_raw,meter_raw,slot,label,proof,ordinary_load_only,session,read_current,read_relay,read_meters,session_lock,still_authorized):
        if ordinary_load_only is not True or type(proof) is not str or len(proof)>64:raise ValueError("explicit load classification required")
        p=self.pending
        if p is None or p[0]!=proof or p[1]!=session:raise ValueError("foreign or unknown confirmation")
        self.pending=None
        if time.monotonic()>=p[2] or hashlib.sha256(raw).digest()!=p[3] or relay_raw!=p[4] or meter_raw!=p[5] or (slot,label)!=p[6:8]:raise ValueError("stale role selection")
        identity=_inspect(raw,relay_raw,meter_raw,slot,label)
        if identity!=p[8]:raise ValueError("different device")
        rows=validate_registry(json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant))
        rows[slot-1]["role"]="general"
        replace_registry(path,raw,{"version":1,"devices":rows},p[2],read_current,session_lock,
                         lambda:still_authorized() and read_relay()==relay_raw and read_meters()==meter_raw)
        return dict(state="classified",registry_slot=slot,label=label,role="general",control_enabled=False)
