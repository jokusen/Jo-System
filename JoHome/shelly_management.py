# SPDX-License-Identifier: EUPL-1.2
"""Read-only first stage of a local Shelly device manager.

The explicitly selected, operator-owned registry binds local IPv4 endpoints
and expected reported device IDs. Nothing is discovered, configured, switched,
updated, or sent to a cloud. Method support is a capability, never permission.
Plain local HTTP identity matching is not cryptographic device authentication.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from JoPower.shelly_local import _address, _ReadOnlyTransport

MAX_DEVICES=16
_ROLES={"house_main","ev_charging","jolab_power","ble_gateway","general"}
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


def _capture_one(row):
    result=_base(row)
    transport=_ReadOnlyTransport(row["address"],2.0)
    try:
        first=_identity(transport.call("Shelly.GetDeviceInfo"),row["device_id"])
        if first is None: return dict(result,state="identity_mismatch")
        methods=transport.call("Shelly.ListMethods").get("methods")
        if (type(methods) is not list or not 1<=len(methods)<=2048
                or any(type(m) is not str or not _METHOD.fullmatch(m) for m in methods)
                or len(set(methods))!=len(methods)):
            raise ValueError("method list")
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
    results=[_capture_one(row) for row in rows]
    valid=sum(r["state"]=="ok" for r in results)
    return dict(schema="johome.shelly-device-inventory/v1",observed_at=datetime.now(timezone.utc).isoformat(),
                state="ok" if valid==len(rows) else "partial" if valid else "unavailable",
                device_count=len(rows),devices_valid=valid,devices=results,control_enabled=False)
