# SPDX-License-Identifier: EUPL-1.2
"""One read-only PV acquisition. No diagnostic gate imports, credentials or live launcher."""
import asyncio
import re


async def audit_proxy_slots(api):
    """Read the authenticated proxy slot snapshot, without scanning or connecting BLE."""
    if api is None or api.is_connected is not True:
        return False
    future = asyncio.get_running_loop().create_future()
    def receive(free, limit, allocated):
        if not future.done():
            future.set_result(type(free) is int and type(limit) is int
                              and free == limit and limit > 0
                              and type(allocated) is list and allocated == [])
    unsubscribe = api.subscribe_bluetooth_connections_free(receive)
    try:
        return await asyncio.wait_for(future, timeout=5) is True
    finally:
        unsubscribe()

async def acquire(*,authorized,manager_factory,activate_manager,proxy_factory,client_factory,
                  session_factory,require_backend,classify,target_mac,target_rmi,client_id,
                  sleep=asyncio.sleep,verify_proxy_slots=None,confirm_transient=None):
    report=dict(result='PV_TRANSPORT_NOT_APPROVED', production_written=False,samples=[],
                gatt_cleanup='not_created',proxy_cleanup='not_started',manager_cleanup='NOT_CREATED')
    if await authorized() is not True:
        return report
    if (type(target_rmi) is not str or re.fullmatch(r"RMI-[0-9A-F]{12}",target_rmi) is None
            or type(target_mac) is not str or re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}",target_mac) is None):
        report["result"]="PV_TARGET_INVALID"
        return report
    target_mac=target_mac.upper()
    manager=proxy=client=session=source=api=None
    stage="manager_setup"
    transient=False
    try:
        async with asyncio.timeout(45):
            manager=manager_factory()
            activate_manager(manager)
            await manager.async_setup()
            stage="proxy_setup"
            proxy=proxy_factory()
            await proxy.start()
            api=getattr(proxy,'_cli',None)
            stage="discovery"
            for i in range(9):
                device=manager.async_ble_device_from_address(target_mac,connectable=True)
                if device is not None: break
                if i<8: await sleep(1)
            else:
                report['result']='TARGET_NOT_VISIBLE'
                return report
            if device.address.upper()!=target_mac:
                report['result']='TARGET_MISMATCH'
                return report
            source=device.details.get('source') if isinstance(device.details,dict) else None
            scanner=manager.async_scanner_by_source(source) if source else None
            stage="backend"
            backend=require_backend(device,scanner,target_mac)
            if backend is None or backend is False:
                report["result"]="PV_BACKEND_UNVERIFIED"
                return report
            if await authorized() is not True:
                return report
            stage="client_setup"
            client=client_factory(device,proxy_backend=backend,sn=target_rmi[4:],
                                  ble_id=client_id,timeout=7,max_reconnect_attempts=0)
            stage="connect"
            await client.connect()
            stage="session_setup"
            session=session_factory(client,target_mac=target_mac,target_rmi=target_rmi,
                                    read_limit=1,request_time_fields=True)
            if not client.is_connected:
                report['result']='LINK_NOT_CONNECTED'
                return report
            if await authorized() is not True:
                return report
            stage="nonce"
            await client.async_extract_enc_rand()
            if await authorized() is not True:
                return report
            stage="login"
            report['result']=await session.login()
            if report['result']!='LOGIN_CONFIRMED': return report
            if await authorized() is not True:
                report['result']='PV_TRANSPORT_NOT_APPROVED'
                return report
            stage="read"
            code,record=await session.read_once()
            report['result']=code
            if code=='AC_SAMPLE_NOT_PERSISTED':
                report['samples']=[{key:record[key] for key in ('observed_at_utc','ac_power_w')}]
                report['result']='AC_SINGLE_PROBE_COMPLETE'
    except Exception as exc:
        report['result']='PV_TRANSPORT_FAILED'
        report['failure_stage']=stage
        # A typed error and a disconnected client after an exception do not
        # prove remote link loss: the provider may have disconnected locally.
        # Require explicit evidence from the trusted, version-pinned adapter.
        if (isinstance(exc,(ConnectionError,TimeoutError)) and stage in {"connect","nonce","read"}
                and confirm_transient is not None):
            try:
                transient = (client is not None and client.is_connected is False
                             and confirm_transient(client,stage,exc) is True)
            except Exception:
                transient = False
    finally:
        async def cleanup():
            if client is not None:
                report['gatt_cleanup']='CLEANUP_UNVERIFIED'
                try:
                    if session is not None:
                        report['gatt_cleanup']=await asyncio.wait_for(session.close(),timeout=12)
                    else:
                        link=getattr(client,"_client",None)
                        await asyncio.wait_for(client.disconnect(),timeout=12)
                        if link is not None and link.is_connected is False:
                            report['gatt_cleanup']='CLIENT_DISCONNECTED'
                except (Exception,asyncio.CancelledError):
                    pass
                finally:
                    try:client.enc_rand=None
                    except (Exception,asyncio.CancelledError):report["gatt_cleanup"]="CLEANUP_UNVERIFIED"
            if transient and report['gatt_cleanup']=='CLIENT_DISCONNECTED' and verify_proxy_slots is not None:
                try:
                    if await authorized() is True:
                        report['proxy_slots_verified'] = await asyncio.wait_for(
                            verify_proxy_slots(api), timeout=6) is True
                except (Exception, asyncio.CancelledError):
                    report['proxy_slots_verified'] = False
            if proxy is not None:
                report['proxy_cleanup']='CLEANUP_UNVERIFIED'
                try:
                    await asyncio.wait_for(proxy.stop(),timeout=10)
                    if (all(x is None or x.is_connected is False for x in (api,getattr(proxy,'_cli',None)))
                            and (source is None or manager.async_scanner_by_source(source) is None)):
                        report['proxy_cleanup']='DISCONNECTED_AND_SCANNER_GONE'
                except (Exception,asyncio.CancelledError):
                    pass
            if manager is not None:
                try:manager.async_stop()
                except (Exception,asyncio.CancelledError):report['manager_cleanup']='CLEANUP_UNVERIFIED'
                else:report['manager_cleanup']='MANAGER_STOPPED'
            clean=(report['gatt_cleanup'] in {'CLIENT_DISCONNECTED','not_created'}
                   and report['proxy_cleanup']=='DISCONNECTED_AND_SCANNER_GONE'
                   and report['manager_cleanup']=='MANAGER_STOPPED')
            if not clean:
                report['result']='CLEANUP_UNVERIFIED'
                report['samples']=[]
            if session is not None and session.first_read is not None:
                try:
                    report['first_read_observation']={'classification':classify(session.first_read,cleanup_verified=clean)}
                except (Exception,asyncio.CancelledError):
                    report["result"]="PV_REPLY_UNVERIFIED"
                    report["samples"]=[]
            # Only explicitly proven transport loss is a recoverable gap.
            # Never reinterpret a login failure or an unknown/invalid reply.
            observation=report.get("first_read_observation", {})
            classification=observation.get("classification")
            if (transient and clean and report["result"]=="PV_TRANSPORT_FAILED"
                    and report.get("proxy_slots_verified") is True
                    and ((stage in {"connect","nonce"} and classification is None)
                         or (stage=="read" and classification in {
                             "LINK_DOWN_BEFORE_LOCAL_CLEANUP","LINK_DOWN_BEFORE_REQUEST"}))):
                report["result"]="PV_TRANSIENT_LINK_LOST"
        # Run teardown in a separate task: repeated cancellation of the
        # acquisition cannot interrupt the bounded individual cleanup stages.
        teardown=asyncio.create_task(cleanup())
        cancelled=False
        while not teardown.done():
            try:
                await asyncio.shield(teardown)
            except asyncio.CancelledError:
                cancelled=True
        teardown.result()
        if cancelled:
            raise asyncio.CancelledError()
    return report
