# SPDX-License-Identifier: EUPL-1.2
"""Read-only first stage of a local Shelly device manager.

The explicitly selected, operator-owned registry binds local IPv4 endpoints
and expected reported device IDs. The inventory itself does not discover, register, configure, switch,
update, or contact a cloud. Method support is a capability, never permission.
Plain local HTTP identity matching is not cryptographic device authentication.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
import hmac,json,secrets
from ipaddress import IPv4Address
from math import isfinite
from JoPower.shelly_local import _address, _ReadOnlyTransport

MAX_DEVICES=16
_ROLES={"house_main","ev_charging","jolab_power","ble_gateway","general","unassigned"}
_COMPONENT=re.compile(r"([a-z][a-z0-9_]{0,30})(?::(0|[1-9][0-9]{0,2}))?\Z")
_KNOWN={"ble","bthome","bthomedevice","bthomesensor","cloud","em","emdata","eth","input","light","rgb","rgbw","cover","switch","sys","temperature","wifi","mqtt","ws","matter","modbus","knx","plugs_ui","humidity","devicepower"}
_TOKEN=re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+:-]{0,95}\Z")
_METHOD=re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,95}\Z")


def _token(value):
    return value if type(value) is str and _TOKEN.fullmatch(value) else None


def _label(value):
    return (type(value) is str and 0<len(value)<=80 and value.strip()==value
            and all(c.isprintable() for c in value))


def validate_registry(config):
    if (type(config) is not dict or set(config)!={"version","devices"}
            or type(config["version"]) is not int or config["version"]!=1
            or type(config["devices"]) is not list or not 1<=len(config["devices"])<=MAX_DEVICES):
        raise ValueError("device registry")
    ids=set();endpoints=set();labels=set();rows=[]
    for item in config["devices"]:
        if (type(item) is not dict or set(item)!={"label","address","device_id","role"}
                or not _label(item["label"]) or not _token(item["device_id"])
                or type(item["role"]) is not str or item["role"] not in _ROLES):
            raise ValueError("device registry row")
        endpoint=_address(item["address"])
        id_key=item["device_id"].casefold();label_key=item["label"].casefold()
        if endpoint in endpoints or id_key in ids or label_key in labels:
            raise ValueError("duplicate device binding")
        endpoints.add(endpoint);ids.add(id_key);labels.add(label_key);rows.append(dict(item))
    return rows


def _base(row):
    return dict(label=row["label"],role=row["role"],critical_role=row["role"]!="general",
                state="unavailable",generation=None,model=None,firmware=None,
                stable_update_version=None,cloud_connected=None,switch_channels=[],components=[],
                capabilities={},normal_switch_candidate=False,control_enabled=False,
                device_authenticated=False,reported_identity_match=False)


def _identity(info,expected):
    if info.get("id")!=expected:
        return None
    if (type(info.get("gen")) is not int or info["gen"]<2
            or not _token(info.get("model")) or not _token(info.get("ver"))):
        raise ValueError("unsupported or malformed device identity")
    return (info["gen"],info["model"],info["ver"])


def _capabilities(methods,components,switches):
    def supports(*names): return all(x in methods for x in names)
    return dict(firmware_update=supports("Shelly.CheckForUpdate","Shelly.Update"),
                configuration=supports("Shelly.GetConfig"),
                cloud_config="cloud" in components and supports("Cloud.SetConfig"),
                switch=bool(switches) and supports("Switch.Set"),
                switch_config="switch" in components and supports("Switch.SetConfig"),
                wifi_config="wifi" in components and supports("Wifi.SetConfig"),
                ethernet_config="eth" in components and supports("Eth.SetConfig"),
                system_config="sys" in components and supports("Sys.SetConfig"),
                backup=supports("Sys.CreateBackup"),restore=supports("Sys.RestoreBackup"),
                schedule_read=supports("Schedule.List"),schedule_create=supports("Schedule.Create"),
                bthome_enrollment="bthome" in components and supports("BTHome.AddDevice"))


def _methods(transport):
    methods=transport.call("Shelly.ListMethods").get("methods")
    if (type(methods) is not list or not 1<=len(methods)<=2048
            or any(type(m) is not str or not _METHOD.fullmatch(m) for m in methods)
            or len(set(methods))!=len(methods)):
        raise ValueError("method list")
    return set(methods)


def _capture_one(row):
    result=_base(row)
    transport=_ReadOnlyTransport(row["address"],2.0)
    try:
        first=_identity(transport.call("Shelly.GetDeviceInfo"),row["device_id"])
        if first is None: return dict(result,state="identity_mismatch")
        methods=_methods(transport)
        status=transport.call("Shelly.GetStatus")
        second=_identity(transport.call("Shelly.GetDeviceInfo"),row["device_id"])
        if first!=second: return dict(result,state="identity_mismatch")
        components=set();switches=[]
        for key,value in status.items():
            match=_COMPONENT.fullmatch(key)
            if not match or match[1] not in _KNOWN or type(value) is not dict: continue
            components.add(match[1])
            if match[1]=="switch" and match[2] is not None:
                channel=int(match[2])
                if channel<=255 and type(value.get("id")) is int and value["id"]==channel:
                    switches.append(dict(id=channel,output=value.get("output") if type(value.get("output")) is bool else None))
        switches.sort(key=lambda x:x["id"])
        cloud=status.get("cloud");cloud=cloud.get("connected") if type(cloud) is dict else None
        sys=status.get("sys");updates=sys.get("available_updates") if type(sys) is dict else None
        stable=updates.get("stable") if type(updates) is dict else None
        capabilities=_capabilities(set(methods),components,switches)
        return dict(result,state="ok",generation=first[0],model=first[1],firmware=first[2],
                    stable_update_version=_token(stable.get("version")) if type(stable) is dict else None,
                    cloud_connected=cloud if type(cloud) is bool else None,
                    switch_channels=switches,components=sorted(components),capabilities=capabilities,
                    normal_switch_candidate=row["role"]=="general" and capabilities["switch"],
                    reported_identity_match=True)
    except OSError:
        return result
    except (ValueError,TypeError,OverflowError,RecursionError):
        return dict(result,state="invalid_response")


def capture(config):
    """One manual, bounded-size read of each configured endpoint; no retries."""
    rows=validate_registry(config)
    results=[dict(_capture_one(row),registry_slot=index) for index,row in enumerate(rows,1)]
    valid=sum(r["state"]=="ok" for r in results)
    return dict(schema="johome.shelly-device-inventory/v1",observed_at=datetime.now(timezone.utc).isoformat(),
                state="ok" if valid==len(rows) else "partial" if valid else "unavailable",
                device_count=len(rows),devices_valid=valid,devices=results,control_enabled=False)


# Explicit, non-transferrable read-only selection. Settings are never RPC
# arguments supplied by the browser. Snapshot data has no write authority.
_WIFI_STATES={"disconnected","connecting","connected","got ip"}
_INITIAL_STATES={"off","on","restore_last","match_input"}
_INPUT_MODES={"momentary","follow","flip","detached","activate"}
_TIMESPEC=re.compile(r"[0-9A-Za-z*?,/#@:+\- ]{1,100}\Z")


def _enum(value,choices):
    return value if type(value) is str and value in choices else None


def _boolean(value):return value if type(value) is bool else None


def _delay(value):
    return value if type(value) in (int,float) and 0<=value<=31_536_000 and isfinite(value) else None


def _network(status):
    wifi=status.get("wifi");eth=status.get("eth")
    wifi=wifi if type(wifi) is dict else {}
    rssi=wifi.get("rssi")
    ip=eth.get("ip") if type(eth) is dict else None
    present=None
    if type(eth) is dict:
        if ip is None:present=False
        elif type(ip) is str:
            try:present=not IPv4Address(ip).is_unspecified
            except ValueError:pass
    return dict(wifi_status=_enum(wifi.get("status"),_WIFI_STATES),
                wifi_rssi_dbm=rssi if type(rssi) is int and -120<=rssi<=0 else None,
                ethernet_address_present=present)


def _optional(supported,fetch,normalize,failed):
    if not supported:return dict(failed,state="unsupported")
    try:return dict(normalize(fetch()),state="ok")
    except OSError:return dict(failed,state="unavailable")
    except (ValueError,TypeError,OverflowError,RecursionError):return dict(failed,state="invalid_response")


def _cloud_config(raw,connected):
    if type(raw.get("enable")) is not bool:raise ValueError("cloud config")
    return dict(enabled=raw["enable"],connected=connected)


def _switch_settings(transport,channels):
    if len(channels)>8:raise ValueError("too many switch channels")
    result=[]
    for channel in channels:
        raw=transport.call("Switch.GetConfig",channel)
        if type(raw.get("id")) is not int or raw["id"]!=channel:raise ValueError("switch identity mismatch")
        result.append(dict(id=channel,initial_state=_enum(raw.get("initial_state"),_INITIAL_STATES),
                           auto_on=_boolean(raw.get("auto_on")),auto_off=_boolean(raw.get("auto_off")),
                           auto_on_delay_s=_delay(raw.get("auto_on_delay")),auto_off_delay_s=_delay(raw.get("auto_off_delay")),
                           input_mode=_enum(raw.get("in_mode"),_INPUT_MODES)))
    return dict(channels=result)


_CRON_WORDS={"JAN","FEB","MAR","APR","MAY","JUN","JUL","AUG","SEP","OCT","NOV","DEC","SUN","MON","TUE","WED","THU","FRI","SAT","L","W"}


def _schedule_expression(spec):
    if len(spec.split())==6 and all(word.upper() in _CRON_WORDS for word in re.findall(r"[A-Za-z]+",spec)):
        return spec
    if re.fullmatch(r"@sun(?:rise|set)(?:[+-][0-9]{1,5}[hms]?)?",spec):return spec
    return None


def _schedule_action(call):
    method=call.get("method")
    if method=="Shelly.Update":
        params=call.get("params")
        stage=params.get("stage") if type(params) is dict and "url" not in params else None
        return "firmware_stable" if stage=="stable" else "firmware_beta" if stage=="beta" else "firmware_other"
    if method in ("Switch.Set","Switch.Toggle"):return "switch"
    if method in ("Shelly.CheckForUpdate","Sys.CheckForUpdate"):return "firmware_check"
    if method in ("Script.Start","Script.Stop"):return "script"
    return "other"


def _schedule_settings(raw):
    jobs=raw.get("jobs")
    if type(jobs) is not list or len(jobs)>64:raise ValueError("schedule list")
    seen=set();rows=[]
    for job in jobs:
        if type(job) is not dict:raise ValueError("schedule row")
        ident=job.get("id");enabled=job.get("enable");spec=job.get("timespec");calls=job.get("calls")
        if (type(ident) is not int or not 0<=ident<=65535 or ident in seen or type(enabled) is not bool
                or type(spec) is not str or not _TIMESPEC.fullmatch(spec) or type(calls) is not list or len(calls)>64
                or any(type(call) is not dict for call in calls)):
            raise ValueError("schedule fields")
        seen.add(ident);rows.append(dict(id=ident,enabled=enabled,timespec=_schedule_expression(spec),call_count=len(calls),actions=[_schedule_action(call) for call in calls]))
    return dict(jobs=sorted(rows,key=lambda x:x["id"]))


# Ephemeral opaque binding for before/after observations. Never persist or
# export the underlying registry identity, and invalidate after app restart.
_FIRMWARE_OBSERVATION_KEY=secrets.token_bytes(32)


def _nonnegative_int(value):
    return value if type(value) is int and 0<=value<=2**53-1 else None


def _firmware_maintenance(row,identity,methods,status,schedule):
    system=status.get("sys")
    system=system if type(system) is dict else {}
    updates=system.get("available_updates")
    stable=updates.get("stable") if type(updates) is dict else None
    version=_token(stable.get("version")) if type(stable) is dict else None
    update_state="reported" if version else "none_reported" if type(updates) is dict and "stable" not in updates else "unknown"
    steps=stable.get("nsteps") if type(stable) is dict else None
    multi_step=type(stable) is dict and "nsteps" in stable
    restart=_boolean(system.get("restart_required"))
    backup=system.get("backup")
    backup=backup if type(backup) is dict else {}
    backup_timestamp=_nonnegative_int(backup.get("created"))
    backup_failed="error" in backup and backup["error"] is not None
    active_ids=None
    uncertain_schedule=False
    if schedule["state"]=="ok":
        active=[j for j in schedule["jobs"] if j["enabled"]]
        active_ids=[j["id"] for j in active if any(a in ("firmware_stable","firmware_beta","firmware_other") for a in j["actions"])]
        uncertain_schedule=any(j["timespec"] is None or any(a in ("other","script") for a in j["actions"]) for j in active)
    supports={"Shelly.CheckForUpdate","Shelly.Update"}<=methods
    blockers=[]
    if row["role"]!="general":blockers.append("protected_role")
    if not supports:blockers.append("update_unsupported")
    if update_state=="unknown":blockers.append("stable_update_unknown")
    elif update_state=="none_reported" or version==identity[2]:blockers.append("no_new_stable_version_reported")
    if multi_step:blockers.append("multi_step_update")
    if restart is None:blockers.append("restart_state_unknown")
    elif restart:blockers.append("restart_required")
    if active_ids is None or uncertain_schedule:blockers.append("schedule_unknown")
    if active_ids:blockers.append("firmware_schedule_active")
    # Backup metadata does not prove a usable independent restore or a firmware
    # downgrade. Keep the operator's physical readiness separate from readings.
    binding=hmac.digest(_FIRMWARE_OBSERVATION_KEY,json.dumps([row,identity[:2]],sort_keys=True,separators=(",",":")).encode(),"sha256").hex()
    return dict(binding=binding,current_version=identity[2],reported_stable_version=version,
                update_state=update_state,update_method_supported=supports,check_method_supported="Shelly.CheckForUpdate" in methods,
                multi_step_reported=multi_step,remaining_update_steps=steps if type(steps) is int and steps in (0,1) else None,
                restart_required=restart,uptime_seconds=_nonnegative_int(system.get("uptime")),
                config_revision=_nonnegative_int(system.get("cfg_rev")),schedule_revision=_nonnegative_int(system.get("schedule_rev")),
                active_firmware_schedule_ids=active_ids,backup_create_supported="Sys.CreateBackup" in methods,
                backup_restore_supported="Sys.RestoreBackup" in methods,backup_reported_created=backup_timestamp,
                backup_reported_failed=backup_failed,backup_verified=False,update_enabled=False,
                manual_update_blockers=blockers)


def capture_settings(config,slot,label):
    """One specifically selected registry member's sanitized settings; no writes.

    Slot plus unchanged unique label prevent an accidental read of a reordered
    device. Registry is trusted local operator config, but the reported device
    identity is rechecked. Schedule calls are classified into fixed labels; raw methods/parameters are never exported.
    """
    rows=validate_registry(config)
    if type(slot) is not int or not 1<=slot<=len(rows) or type(label) is not str or rows[slot-1]["label"]!=label:
        raise ValueError("stale device selection")
    row=rows[slot-1];transport=_ReadOnlyTransport(row["address"],2.0)
    base=dict(schema="johome.shelly-device-settings/v1",registry_slot=slot,label=label,role=row["role"],
              state="unavailable",reported_identity_match=False,device_authenticated=False,control_enabled=False,
              cloud=None,network=None,switches=None,schedules=None,firmware_maintenance=None)
    try:
        first=_identity(transport.call("Shelly.GetDeviceInfo"),row["device_id"])
        if first is None:return dict(base,state="identity_mismatch")
        methods=_methods(transport);status=transport.call("Shelly.GetStatus")
        cloud_state=status.get("cloud");connected=_boolean(cloud_state.get("connected")) if type(cloud_state) is dict else None
        cloud=_optional("Cloud.GetConfig" in methods and type(cloud_state) is dict,
                       lambda:transport.call("Cloud.GetConfig"),lambda raw:_cloud_config(raw,connected),
                       dict(enabled=None,connected=connected))
        channels=[]
        for k,v in status.items():
            match=_COMPONENT.fullmatch(k)
            if match and match[1]=="switch" and match[2] is not None and type(v) is dict:
                channel=int(match[2])
                if channel<=255 and type(v.get("id")) is int and v["id"]==channel:channels.append(channel)
        switch=_optional("Switch.GetConfig" in methods and bool(channels),lambda:_switch_settings(transport,sorted(channels)),lambda raw:raw,dict(channels=None))
        schedule=_optional("Schedule.List" in methods,lambda:transport.call("Schedule.List"),_schedule_settings,dict(jobs=None))
        second=_identity(transport.call("Shelly.GetDeviceInfo"),row["device_id"])
        if first!=second:return dict(base,state="identity_mismatch")
        good=not any(section["state"] in ("invalid_response","unavailable") for section in (cloud,switch,schedule))
        return dict(base,state="ok" if good else "partial",reported_identity_match=True,network=_network(status),
                    cloud=cloud,switches=switch,schedules=schedule,normal_switch_candidate=row["role"]=="general" and first[:2]==(3,"S3PL-30110EU") and {"Switch.Set","Switch.GetConfig","Schedule.List"}<=methods and channels==[0],role_assignment_candidate=row["role"]=="unassigned" and first[:2]==(3,"S3PL-30110EU") and {"Switch.Set","Switch.GetConfig","Schedule.List"}<=methods and channels==[0],name_config_supported=first[:2] in {(2,"SPEM-003CEBEU"),(2,"SPEM-003CEBEU63"),(3,"S3PL-30110EU")} and {"Sys.GetConfig","Sys.SetConfig"}<=methods,indicator_config_supported=first[:2]==(3,"S3PL-30110EU") and any({ns+".GetConfig",ns+".SetConfig"}<=methods for ns in ("PLUGS_UI","plugs_ui")),firmware_maintenance=_firmware_maintenance(row,first,methods,status,schedule),observed_at=datetime.now(timezone.utc).isoformat())
    except OSError:return base
    except (ValueError,TypeError,OverflowError,RecursionError):return dict(base,state="invalid_response")
