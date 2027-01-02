# SPDX-License-Identifier: EUPL-1.2
"""Explicit selected-device firmware check and single stable update request.

No generic RPC proxy. The existing read-only transport is unchanged. The
first command adapter is restricted to an explicitly general Gen3 Plug M
with an off output and no enabled schedules. It never writes to the registry,
changes configurations, downloads backup files, reboots or retries. The
operator must disconnect the load and accept a possible interruption.
"""
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import hashlib, json, os, secrets, stat, time
from pathlib import Path
from JoHome.shelly_inventory import _unique_pairs
from JoHome.shelly_relay import _invalid_constant
from JoHome.shelly_management import validate_registry,_identity,_methods,_token,_schedule_settings
from JoPower.shelly_local import _address,_ReadOnlyTransport

_TTL=120
_MAX=65536
_MODEL="S3PL-30110EU"
_UPDATE_BODY=b'{"id":1,"method":"Shelly.Update","params":{"stage":"stable"}}'


def _selected(raw,slot,label):
    rows=validate_registry(json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant))
    if type(slot) is not int or not 1<=slot<=len(rows) or type(label) is not str or rows[slot-1]["label"]!=label:
        raise ValueError("stale selection")
    return rows[slot-1]


def _exchange(address,update=False):
    # No method, URL, stage, credentials or parameters from the caller.
    host,port=_address(address)
    conn=HTTPConnection(host,port,timeout=5 if not update else 3)
    try:
        headers={"Accept":"application/json","Connection":"close"}
        if update:
            conn.request("POST","/rpc",body=_UPDATE_BODY,headers={**headers,"Content-Type":"application/json"})
        else:
            conn.request("GET","/rpc/Shelly.CheckForUpdate",headers=headers)
        with conn.getresponse() as r:
            if r.status!=200 or r.length is not None and r.length>_MAX:raise OSError("firmware RPC unsuccessful")
            payload=r.read(_MAX+1)
            if r.length not in (0,None) or len(payload)>_MAX:raise OSError("incomplete or oversized response")
        return json.loads(payload,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
    except HTTPException as e:raise OSError("firmware transport failed") from e
    finally:conn.close()


def _inspect(row):
    transport=_ReadOnlyTransport(row["address"],2.)
    info=transport.call("Shelly.GetDeviceInfo");first=_identity(info,row["device_id"])
    if first is None:raise ValueError("identity mismatch")
    methods=_methods(transport)
    if "Shelly.CheckForUpdate" not in methods:raise ValueError("check unsupported")
    # Explicit, fresh manufacturer check on this device only. This may contact
    # the manufacturer's update service from the device; no update is started.
    fresh=_exchange(row["address"])
    if type(fresh) is not dict or "error" in fresh:raise ValueError("invalid version result")
    stable=fresh.get("stable")
    version=_token(stable.get("version")) if type(stable) is dict else None
    if "stable" in fresh and version is None:raise ValueError("malformed stable update")
    reasons=[]
    if row["role"]!="general":reasons.append("protected_role")
    if first[:2]!=(3,_MODEL) or info.get("auth_en") is not False:reasons.append("unsupported_update_adapter")
    if not version or version==first[2]:reasons.append("no_new_stable_version")
    if type(stable) is dict and "nsteps" in stable:reasons.append("multi_step")
    if "Shelly.Update" not in methods:reasons.append("update_unsupported")
    # Only inspect control-specific details for the narrowly supported general
    # plug: all other models/roles can still perform the explicit fresh check.
    if not reasons:
        state=transport.call("Shelly.GetStatus");system=state.get("sys")
        if type(system) is not dict or system.get("restart_required") is not False:reasons.append("restart_unknown_or_required")
        switch=state.get("switch:0")
        if (type(switch) is not dict or type(switch.get("id")) is not int or switch["id"]!=0 or switch.get("output") is not False
                or any(k.startswith(("switch:","cover:","light:","rgb:","rgbw:","script:","bthomedevice:","bthomesensor:")) and k!="switch:0" for k in state)):
            reasons.append("load_or_component_unsafe")
        if "Switch.GetConfig" not in methods:reasons.append("switch_config_unknown")
        else:
            config=transport.call("Switch.GetConfig",0)
            if type(config.get("id")) is not int or config["id"]!=0 or config.get("initial_state")!="off" or config.get("auto_on") is not False or config.get("auto_off") is not False:
                reasons.append("switch_config_unknown_or_unsafe")
        if "Schedule.List" not in methods:reasons.append("schedules_unknown")
        else:
            schedule=_schedule_settings(transport.call("Schedule.List"))
            if any(j["enabled"] for j in schedule["jobs"]):reasons.append("schedule_active")
    second_info=transport.call("Shelly.GetDeviceInfo");second=_identity(second_info,row["device_id"])
    if first!=second or info.get("auth_en")!=second_info.get("auth_en"):raise ValueError("identity changed")
    return first,version,reasons


class AttemptLedger:
    """Owner-only durable record written before dispatch, never by polling."""
    def __init__(self,path):
        self.path=Path(path).with_name("shelly-firmware-attempts.json")

    def _open(self):
        fd=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        st=os.fstat(fd)
        if st.st_uid!=os.getuid() or st.st_mode&0o022:
            os.close(fd);raise ValueError("unsafe attempt directory")
        return fd

    def _read(self,directory):
        try:fd=os.open(self.path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=directory)
        except FileNotFoundError:return None,{}
        with os.fdopen(fd,"rb") as f:
            before=os.fstat(f.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_uid!=os.getuid() or before.st_mode&0o077 or before.st_size>8192:
                raise ValueError("unsafe attempt receipt")
            raw=f.read(8193);after=os.fstat(f.fileno())
        if len(raw)>8192 or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError("changed attempt receipt")
        data=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if type(data) is not dict or set(data)!={"version","attempted"} or type(data["version"]) is not int or data["version"]!=1:
            raise ValueError("invalid attempt receipt")
        entries=data["attempted"]
        if type(entries) is not dict or len(entries)>16 or any(not _token(k) or not _token(v) for k,v in entries.items()):
            raise ValueError("invalid attempt entries")
        return raw,entries

    def load(self):
        fd=self._open()
        try:return self._read(fd)[1]
        finally:os.close(fd)

    def reserve(self,device_id,current_version,target):
        fd=self._open();temp=None
        try:
            raw,entries=self._read(fd)
            if device_id in entries and entries[device_id]!=current_version:raise ValueError("previous attempt not observed")
            if device_id not in entries and len(entries)>=16:raise ValueError("attempt ledger full")
            entries[device_id]=target
            encoded=(json.dumps({"version":1,"attempted":entries},sort_keys=True)+"\n").encode()
            name=".shelly-attempt-"+secrets.token_hex(16)
            out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd);temp=name
            with os.fdopen(out,"wb") as f:
                os.fchmod(f.fileno(),0o600);f.write(encoded);f.flush();os.fsync(f.fileno())
            if self._read(fd)[0]!=raw:raise ValueError("attempt ledger changed")
            if raw is None:
                os.link(temp,self.path.name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
                os.unlink(temp,dir_fd=fd);temp=None
            else:
                os.replace(temp,self.path.name,src_dir_fd=fd,dst_dir_fd=fd);temp=None
            os.fsync(fd)
        finally:
            try:
                if temp is not None:os.unlink(temp,dir_fd=fd)
            finally:os.close(fd)


class FirmwareActions:
    """JoHome serializes these methods with its existing device registry lock."""
    def __init__(self):
        self.pending=None

    def check(self,raw,slot,label,session,ledger,dependency_check):
        row=_selected(raw,slot,label)
        identity,version,reasons=_inspect(row)
        if row["role"]=="general" and dependency_check(row):reasons.append("configured_dependency")
        ident=row["device_id"].casefold()
        attempts=ledger.load()
        if ident in attempts and identity[2]!=attempts[ident]:reasons.append("previous_outcome_unverified")
        if ident not in attempts and len(attempts)>=16:reasons.append("attempt_limit")
        self.pending=None
        proof=None
        if not reasons:
            proof=secrets.token_urlsafe(32)
            self.pending=(proof,session,time.monotonic()+_TTL,hashlib.sha256(raw).digest(),slot,label,identity,version)
        return dict(state="checked",registry_slot=slot,label=label,current_version=identity[2],
                    reported_stable_version=version,manual_update_candidate=not reasons,
                    blockers=reasons,proof=proof,expires_in_seconds=_TTL if proof else None,
                    observed_at=datetime.now(timezone.utc).isoformat(),manufacturer_check=True,
                    control_enabled=False,device_authenticated=False)

    def update(self,raw,slot,label,proof,load_disconnected,session,read_current,session_lock,still_authorized,ledger,dependency_check):
        if type(proof) is not str or len(proof)>64 or load_disconnected is not True:raise ValueError("explicit confirmation required")
        p=self.pending
        if p is None or p[0]!=proof or p[1]!=session:raise ValueError("unknown or foreign confirmation")
        self.pending=None # single use, including a failed fresh recheck
        if time.monotonic()>=p[2] or hashlib.sha256(raw).digest()!=p[3] or (slot,label)!=p[4:6]:
            raise ValueError("stale confirmation")
        row=_selected(raw,slot,label)
        if row["role"]!="general" or dependency_check(row):raise ValueError("protected or dependent device")
        identity,version,reasons=_inspect(row)
        if reasons or identity!=p[6] or version!=p[7]:
            raise ValueError("device or maintenance conditions changed")
        # A logout and command dispatch have a defined ordering. Hold no
        # session lock during preflight I/O; no retry on ambiguous delivery.
        with session_lock:
            if not still_authorized() or time.monotonic()>=p[2] or read_current()!=raw or dependency_check(row):raise ValueError("selection, session or dependency changed")
            ledger.reserve(row["device_id"].casefold(),identity[2],version)
            if not still_authorized() or time.monotonic()>=p[2] or read_current()!=raw or dependency_check(row):raise ValueError("selection, session or dependency changed after reservation")
            try:
                reply=_exchange(row["address"],update=True)
                accepted=(type(reply) is dict and type(reply.get("id")) is int and reply["id"]==1
                          and reply.get("src")==row["device_id"] and "error" not in reply
                          and (("result" in reply and "params" not in reply and reply["result"] is None)
                               or ("params" in reply and "result" not in reply and reply["params"] is None)))
            except (OSError,ValueError,TypeError,OverflowError,RecursionError):accepted=False
        return dict(state="request_acknowledged" if accepted else "outcome_unknown",registry_slot=slot,label=label,
                    previous_version=identity[2],previously_reported_stable_version=version,
                    version_pinned=False,update_completion_verified=False,retry_automatic=False,control_enabled=False)
