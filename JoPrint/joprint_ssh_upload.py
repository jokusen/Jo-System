#!/usr/bin/env python3
# SPDX-License-Identifier: EUPL-1.2
"""Opt-in upload of one verified released file via restricted SSH transport."""
import argparse
import json
import os
from pathlib import Path
import stat
import re
import subprocess
import selectors
import time
import sys
if __package__:
    from . import joprint_upload as approval
    from .joprint_ssh_receiver import MAX_HEADER
else:
    import joprint_upload as approval
    from joprint_ssh_receiver import MAX_HEADER

def ssh_args(command, *, destination, key, known_hosts):
    if command not in ("joprint-upload-v1","joprint-probe-v1"):
        raise ValueError("command_denied")
    # Explicit trusted restricted user and canonical hostname; no shell or SSH options.
    if not isinstance(destination,str) or not re.fullmatch(r"[a-z_][a-z0-9_-]*@[a-z0-9][a-z0-9.-]*",destination):
        raise ValueError("invalid_destination")
    user, host = destination.split("@")
    if user == "root" or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label)
                                 for label in host.split(".")):
        raise ValueError("invalid_destination")
    key, known_hosts = Path(key), Path(known_hosts)
    if key == known_hosts:
        raise ValueError("distinct_key_and_pin_required")
    for p in (key, known_hosts):
        if not p.is_absolute() or ".." in p.parts or re.fullmatch(r"[A-Za-z0-9_./-]+", str(p)) is None:
            raise ValueError("unsafe_ssh_configuration_path")
        if any(x.is_symlink() for x in (p, *p.parents)):
            raise ValueError("unsafe_ssh_configuration_path")
        s = p.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077 or s.st_nlink != 1:
            raise ValueError("unsafe_or_missing_ssh_configuration")
    return ["ssh","-T","-F","/dev/null","-o","BatchMode=yes","-o","IdentitiesOnly=yes",
            "-o","StrictHostKeyChecking=yes","-o","GlobalKnownHostsFile=/dev/null",
            "-o","UserKnownHostsFile="+str(known_hosts),"-o","ConnectTimeout=5",
            "-o","ClearAllForwardings=yes","-o","IdentityAgent=none","-o","UpdateHostKeys=no",
            "-o","PasswordAuthentication=no","-o","KbdInteractiveAuthentication=no",
            "-o","PreferredAuthentications=publickey","-i",str(key),destination,command]

def _bounded_exchange(args, payload):
    """Bound the trusted SSH child's receipt and execution time without buffering stderr."""
    deadline = time.monotonic() + 30.0
    proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    output = bytearray()
    sent = 0
    try:
        with selectors.DefaultSelector() as selector:
            os.set_blocking(proc.stdout.fileno(), False)
            selector.register(proc.stdout, selectors.EVENT_READ)
            if payload:
                os.set_blocking(proc.stdin.fileno(), False)
                selector.register(proc.stdin, selectors.EVENT_WRITE)
            else:
                proc.stdin.close()
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("ssh_receipt_timeout")
                events = selector.select(remaining)
                if not events:
                    raise ValueError("ssh_receipt_timeout")
                for event, mask in events:
                    if event.fileobj is proc.stdout:
                        try:
                            chunk = os.read(proc.stdout.fileno(), MAX_HEADER + 1 - len(output))
                        except BlockingIOError:
                            continue
                        if not chunk:
                            selector.unregister(proc.stdout)
                        else:
                            output.extend(chunk)
                            if len(output) > MAX_HEADER:
                                raise ValueError("ssh_receipt_oversized")
                    else:
                        try:
                            sent += os.write(proc.stdin.fileno(), payload[sent:sent+65536])
                        except BlockingIOError:
                            continue
                        if sent == len(payload):
                            selector.unregister(proc.stdin)
                            proc.stdin.close()
        if proc.wait(timeout=max(0.0, deadline - time.monotonic())) != 0:
            raise ValueError("ssh_or_receiver_refused")
        return approval._json(bytes(output))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def exchange(command, payload=b"", *, destination, key, known_hosts):
    return _bounded_exchange(ssh_args(command, destination=destination, key=key,
                                      known_hosts=known_hosts), payload)

def send(approved, transport=None):
    approval._validate_approved(approved)
    if transport is None:
        raise ValueError("explicit_transport_required")
    header = {"name":approved.basename,"size":len(approved.data),"sha256":approved.sha256,"schema":1}
    payload = json.dumps(header,separators=(",",":")).encode()+b"\n"+approved.data
    reply = transport("joprint-upload-v1",payload)
    expected = {"result":"stored",**header,"print_started":False}
    if (not isinstance(reply,dict) or reply != expected or reply.get("print_started") is not False
            or type(reply.get("schema")) is not int or type(reply.get("size")) is not int):
        raise ValueError("missing_verified_receipt")
    return reply

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--destination", required=True)
    p.add_argument("--identity", type=Path, required=True)
    p.add_argument("--known-hosts", type=Path, required=True)
    sub=p.add_subparsers(dest="action",required=True)
    sub.add_parser("probe")
    upload=sub.add_parser("send")
    upload.add_argument("file",type=Path)
    upload.add_argument("release",type=Path)
    args=p.parse_args()
    def transport(command, payload=b""):
        return exchange(command, payload, destination=args.destination, key=args.identity, known_hosts=args.known_hosts)
    try:
        if args.action=="probe":
            result=transport("joprint-probe-v1")
            if result!={"result":"ready","schema":1,"print_started":False} or type(result.get("schema")) is not int or result.get("print_started") is not False:
                raise ValueError("invalid_probe")
        else:
            record=approval._release_record(args.release)
            result=send(approval.approve_file(args.file,record),transport)
        print(json.dumps(result))
        return 0
    except (OSError,ValueError,approval.UploadError,subprocess.SubprocessError) as e:
        print(json.dumps({"result":"refused","reason":type(e).__name__}))
        return 2

if __name__=="__main__":
    sys.exit(main())
