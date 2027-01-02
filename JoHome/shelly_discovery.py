# SPDX-License-Identifier: EUPL-1.2
"""Explicit, read-only discovery/probing of local Shelly candidates.

No network-wide scan, provisioning, registration, device commands or cloud.
Untrusted mDNS advertisements are hints only. A candidate is read at a fixed
HTTP endpoint on a literal IPv4 within a configured private /24, port 80.
A missing announcement is not an offline observation. No raw device IDs or
names from the network are exported; candidate IPv4 is shown only in the
protected local management view. No credentials or retries.
"""
from __future__ import annotations

from datetime import datetime,timezone
from http.client import HTTPConnection,HTTPException
from ipaddress import IPv4Address,IPv4Network
import json,os,re,selectors,subprocess,time
from JoHome.shelly_management import validate_registry,_token
from JoPower.shelly_local import _address,_ReadOnlyTransport
from JoPower.telemetry_summary import _unique_pairs,_invalid_constant

_PRIVATE=tuple(IPv4Network(x) for x in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))
_SERVICES=('_shelly._tcp','_http._tcp')
_MAX_ADVERTISEMENTS=65536
_MAX_CANDIDATES=12
_LEGACY_FW=re.compile(r'[A-Za-z0-9][A-Za-z0-9._+/:@-]{0,95}\Z')
_MAC=re.compile(r'[A-Fa-f0-9]{12}\Z')


def _scopes(rows):
    return {IPv4Network(_address(row['address'])[0]+'/24',strict=False)
            for row in rows if any(IPv4Address(_address(row['address'])[0]) in scope for scope in _PRIVATE)}


def _allowed_ip(text,scopes):
    if type(text) is not str or not re.fullmatch(r'[0-9.]+',text):raise ValueError('literal IPv4 required')
    ip=IPv4Address(text)
    if not any(ip in net and ip not in (net.network_address,net.broadcast_address) for net in scopes):raise ValueError('address not in configured private LAN')
    return str(ip)


def _browse(service):
    if service not in _SERVICES:raise ValueError('service not allowed')
    # Fixed local DNS-SD browse; no shell, arbitrary arguments, or IP scan.
    proc=subprocess.Popen(['/usr/bin/avahi-browse','-r','-p','-t',service],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    deadline=time.monotonic()+8;data=bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout,selectors.EVENT_READ)
            while True:
                left=deadline-time.monotonic()
                if left<=0 or not selector.select(left):raise OSError('mDNS timeout')
                chunk=os.read(proc.stdout.fileno(),4096)
                if not chunk:break
                data.extend(chunk)
                if len(data)>_MAX_ADVERTISEMENTS:raise OSError('mDNS response limit')
        if proc.wait(timeout=max(0.1,deadline-time.monotonic())):raise OSError('mDNS failed')
        return data.decode('utf-8',errors='strict')
    except (subprocess.TimeoutExpired,UnicodeError) as exc:raise OSError('mDNS unavailable') from exc
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
        proc.stdout.close()


def _advertised(raw,service,scopes):
    if type(raw) is not str or len(raw)>_MAX_ADVERTISEMENTS:raise ValueError('mDNS response size')
    result=set()
    for line in raw.splitlines():
        fields=line.split(';',9)
        if len(fields)!=10 or fields[0]!='=' or fields[2]!='IPv4' or fields[4]!=service or fields[5]!='local' or fields[8]!='80':continue
        if service=='_http._tcp' and not fields[6].lower().startswith('shelly'):continue
        try:result.add(_allowed_ip(fields[7],scopes))
        except ValueError:continue
    return result


def _basic(ip):
    # `/shelly` is the documented Gen1/Gen2+ identification-only endpoint.
    conn=HTTPConnection(ip,80,timeout=2)
    try:
        conn.request('GET','/shelly',headers={'Accept':'application/json','Connection':'close'})
        with conn.getresponse() as r:
            if r.status!=200:raise OSError('identity not readable')
            if r.length is not None and r.length>16384:raise ValueError('identity size')
            raw=r.read(16385)
            if len(raw)>16384 or r.length not in (None,0):raise ValueError('identity size')
        result=json.loads(raw,object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        if type(result) is not dict:raise ValueError('identity response')
        return result
    except HTTPException as exc:raise OSError('identity transport') from exc
    finally:conn.close()


def _verify_info(first,second):
    gen=first.get('gen')
    if gen is None or type(gen) is int and gen==1:
        mac=first.get('mac');fw=first.get('fw')
        if (second is not None or not _token(first.get('type')) or type(mac) is not str or not _MAC.fullmatch(mac)
                or type(fw) is not str or not _LEGACY_FW.fullmatch(fw)):raise ValueError('legacy identity')
        return dict(device_id=None,generation=1,model=first['type'],firmware=fw)
    if (type(gen) is not int or gen<2 or type(second) is not dict
            or not _token(first.get('id')) or not _token(first.get('model')) or not _token(first.get('ver'))
            or any(first.get(k)!=second.get(k) for k in ('id','model','gen','ver'))):raise ValueError('identity mismatch')
    return dict(device_id=first['id'],generation=gen,model=first['model'],firmware=first['ver'])


def _probe(ip):
    first=_basic(ip);gen=first.get('gen')
    second=_ReadOnlyTransport(ip,2).call('Shelly.GetDeviceInfo') if type(gen) is int and gen>=2 else None
    return _verify_info(first,second)


def _classify(rows,ip):
    base=dict(address=ip,state='unavailable',label=None,model=None,generation=None,firmware=None,control_enabled=False)
    try:info=_probe(ip)
    except OSError:return base
    except (ValueError,TypeError,OverflowError,RecursionError):return dict(base,state='invalid_response')
    at_address=next((x for x in rows if _address(x['address'])==(ip,80)),None)
    known=next((x for x in rows if x['device_id']==info['device_id']),None)
    if at_address is not None and (known is None or known is not at_address):state='identity_conflict';label=at_address['label']
    elif known is not None:state='known' if at_address is known else 'known_address_changed';label=known['label']
    else:state='legacy_candidate' if info['generation']==1 else 'candidate';label=None
    return dict(base,state=state,label=label,model=info['model'],generation=info['generation'],firmware=info['firmware'])


def discover(config):
    rows=validate_registry(config);scopes=_scopes(rows);ads=set();failed=0
    for service in _SERVICES:
        try:ads.update(_advertised(_browse(service),service,scopes))
        except (OSError,ValueError):failed+=1
    known=[];bound=set()
    for row in rows:
        ip,port=_address(row['address'])
        if port==80:bound.add(ip)
        known.append(dict(label=row['label'],advertised=True if ip in ads and port==80 else None if failed else False))
    extra=sorted(ads-bound,key=IPv4Address);candidates=[_classify(rows,x) for x in extra[:_MAX_CANDIDATES]]
    state='unavailable' if failed==len(_SERVICES) else 'partial' if failed or len(extra)>_MAX_CANDIDATES else 'ok'
    return dict(schema='johome.shelly-discovery/v1',state=state,known=known,candidate_count=len(candidates),
                candidate_limit_reached=len(extra)>_MAX_CANDIDATES,candidates=candidates,observed_at=datetime.now(timezone.utc).isoformat(),control_enabled=False)


def manual_probe(config,address):
    rows=validate_registry(config);ip=_allowed_ip(address,_scopes(rows))
    return _classify(rows,ip)
