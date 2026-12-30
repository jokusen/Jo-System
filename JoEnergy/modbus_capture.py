# SPDX-License-Identifier: EUPL-1.2
"""Receive-only capture of an explicitly selected local TCP gateway.

Adapted from the running JoEnergy recorder. Only TCP receive operations;
no Modbus requests. TCP connectivity does not physically inhibit gateway
TX or prove an electrically passive RS485 installation. Do not start a
second collector or use an unverified gateway.
"""
import argparse
import datetime as dt
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import socket
import stat
import time
import uuid

LOCAL_NETWORKS=tuple(ipaddress.IPv4Network(x) for x in
                     ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","127.0.0.0/8"))
DIR_FLAGS=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
FILE_FLAGS=os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC
MAX_CHUNK=4096


def validate(host, port, duration):
    if type(host) is not str:
        raise ValueError("Explicit local IPv4 gateway required")
    try:
        addr=ipaddress.IPv4Address(host)
        if not any(addr in subnet for subnet in LOCAL_NETWORKS):
            raise ValueError
    except ValueError:
        raise ValueError("Explicit local IPv4 gateway required") from None
    if type(port) is not int or not 1<=port<=65535:
        raise ValueError("Explicit TCP port required")
    if type(duration) is not int or duration<0:
        raise ValueError("Explicit nonnegative duration required")


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def _safe_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid()
            and info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600)


def _directory(path):
    if (not path.is_absolute() or path==Path("/") or path.name in (".","..")
            or path.resolve(strict=False)!=path or path.parent.resolve(strict=True)!=path.parent):
        raise ValueError("Explicit dedicated local directory required")
    fd=os.open("/",DIR_FLAGS)
    try:
        for part in path.parts[1:-1]:
            next_fd=os.open(part,DIR_FLAGS,dir_fd=fd)
            os.close(fd);fd=next_fd
        try:
            os.mkdir(path.name,0o700,dir_fd=fd)
        except FileExistsError:
            pass
        result=os.open(path.name,DIR_FLAGS,dir_fd=fd)
        try:
            info=os.fstat(result)
            if (info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700
                    or not os.path.samestat(info,os.stat(path.name,dir_fd=fd,follow_symlinks=False))):
                raise ValueError("Capture directory must be private")
            return result
        except BaseException:
            os.close(result)
            raise
    finally:
        os.close(fd)


class CaptureDirectory:
    """Private, one-writer journal directory; no existing paths chmod'd."""
    def __init__(self, path):
        self.path=Path(path)
        self.fd=None
        self.lock=None

    def __enter__(self):
        self.fd=_directory(self.path)
        try:
            self.lock=os.open(".capture.lock",os.O_RDWR|os.O_CREAT|FILE_FLAGS,0o600,dir_fd=self.fd)
            if not _safe_file(os.fstat(self.lock)):
                raise ValueError("Unsafe capture lock")
            fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return self
        except BaseException:
            self.__exit__(None,None,None)
            raise

    def __exit__(self,*args):
        if self.lock is not None:
            os.close(self.lock)
            self.lock=None
        if self.fd is not None:
            os.close(self.fd)
            self.fd=None

    def _check_existing(self,name):
        try:
            info=os.stat(name,dir_fd=self.fd,follow_symlinks=False)
        except FileNotFoundError:
            return
        if not _safe_file(info):
            raise ValueError("Unsafe existing capture file")

    def status(self,payload):
        self._check_existing("status.json")
        name=".status-"+uuid.uuid4().hex+".tmp"
        fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|FILE_FLAGS,0o600,dir_fd=self.fd)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as out:
                out.write(json.dumps(payload,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
                out.flush()
                os.fsync(out.fileno())
            self._check_existing("status.json")
            os.replace(name,"status.json",src_dir_fd=self.fd,dst_dir_fd=self.fd)
            os.fsync(self.fd)
        finally:
            try:os.unlink(name,dir_fd=self.fd)
            except FileNotFoundError:pass

    def append(self,received,connection_id):
        if type(received) is not bytes or not 0<len(received)<=MAX_CHUNK:
            raise ValueError("Invalid receive chunk")
        now=dt.datetime.now(dt.timezone.utc)
        name=now.strftime("rx_%Y-%m-%d.jsonl")
        event={"timestamp":now.isoformat(timespec="microseconds"),
               "direction":"bus_to_jostage","hex":received.hex(),
               "length":len(received),"connection_id":connection_id}
        self._check_existing(name)
        fd=os.open(name,os.O_RDWR|os.O_CREAT|os.O_APPEND|FILE_FLAGS,0o600,dir_fd=self.fd)
        with os.fdopen(fd,"a",encoding="utf-8") as out:
            info=os.fstat(out.fileno())
            if (not _safe_file(info)
                    or not os.path.samestat(info,os.stat(name,dir_fd=self.fd,follow_symlinks=False))):
                raise ValueError("Unsafe journal file")
            # A prior interrupted write may lack a trailing newline.
            # Preserve the old bytes and delimit the next complete event;
            # the offline parser treats a malformed tail as a break.
            prefix="\n" if info.st_size and os.pread(out.fileno(),1,info.st_size-1)!=b"\n" else ""
            out.write(prefix+json.dumps(event,separators=(",",":"))+"\n")


def receive(host,port,root,*,duration,connect=socket.create_connection,
            monotonic=time.monotonic,sleep=time.sleep):
    validate(host,port,duration)
    begun=monotonic()
    byte_count=packets=0
    started=utc()

    def remaining():
        return duration-(monotonic()-begun) if duration else float("inf")

    def current(connection,**extra):
        return {"timestamp":utc(),"started":started,"gateway":host,
                "tcp_port":port,"mode":"receive_only","connection":connection,
                "bytes_received":byte_count,"tcp_chunks":packets,**extra}

    with CaptureDirectory(root) as out:
        while remaining()>0:
            out.status(current("connecting"))
            left=remaining()
            if left<=0:
                break
            reason=None
            try:
                sock=connect((host,port),timeout=min(4,left))
            except OSError as error:
                reason=type(error).__name__
            else:
                with sock:
                    # TCP keepalives are not Modbus payload bytes.
                    try:
                        sock.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,1)
                        for option,value in (("TCP_KEEPIDLE",15),("TCP_KEEPINTVL",5),("TCP_KEEPCNT",3)):
                            if hasattr(socket,option):
                                sock.setsockopt(socket.IPPROTO_TCP,getattr(socket,option),value)
                    except OSError as error:
                        reason=type(error).__name__
                    connection_id=uuid.uuid4().hex
                    last_received=last_status=monotonic()
                    if reason is None:
                        out.status(current("connected",connection_id=connection_id))
                    while reason is None:
                        left=remaining()
                        if left<=0:
                            break
                        try:
                            sock.settimeout(min(1.5,left))
                            received=sock.recv(MAX_CHUNK)
                        except socket.timeout:
                            received=None
                        except OSError as error:
                            reason=type(error).__name__
                            break
                        if received==b"":
                            reason="REMOTE_CLOSED"
                            break
                        if received:
                            last_received=monotonic()
                            # Storage/permission errors propagate instead of
                            # masquerading as a reconnectable network error.
                            out.append(received,connection_id)
                            byte_count+=len(received)
                            packets+=1
                        elif monotonic()-last_received>180:
                            reason="IDLE_REFRESH"
                            break
                        if monotonic()-last_status>=5:
                            out.status(current("connected",connection_id=connection_id))
                            last_status=monotonic()
            if reason is not None:
                out.status(current("disconnected",last_error=reason))
                if remaining()>0:
                    sleep(min(3,remaining()))
        out.status(current("stopped"))
    return 0


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host",required=True)
    p.add_argument("--port",type=int,required=True)
    p.add_argument("--state-dir",type=Path,required=True)
    p.add_argument("--duration",type=int,required=True,help="Seconds; explicitly 0 for continuous")
    args=p.parse_args(argv)
    try:
        return receive(args.host,args.port,args.state_dir,duration=args.duration)
    except (OSError,ValueError) as error:
        print("Capture stopped:",type(error).__name__,flush=True)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
