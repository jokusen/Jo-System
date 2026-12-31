"""One-shot, bounded Codex 0.160.1 host acceptance for JoTasks PR44.

The only permitted installed-file mutations are owner-verified removal
of group write permission from the authentic optional npm manifest and native
ELF, after exact package identity and ELF-header checks.
No installation, service restart, auth changes, hardware actions or retries.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import codex_native as native
import codex_provider as provider

class Stop(Exception):
    pass

def guard(ok, reason):
    if not ok:
        raise Stop(reason)

def verify_checkout(expected):
    guard(bool(re.fullmatch(r"[0-9a-f]{40}", expected)), "INVALID_SHA")
    root=Path(__file__).resolve().parent
    guard(root.parent==Path(tempfile.gettempdir()).resolve(), "NOT_ISOLATED_TMP_CHECKOUT")
    head=subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],
          stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True,timeout=5).strip()
    guard(head==expected, "CHECKOUT_SHA_MISMATCH")
    dirty=subprocess.check_output(["git","-C",str(root),"status","--porcelain"],
          stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5)
    guard(not dirty, "DIRTY_CHECKOUT")
    guard(shutil.disk_usage(root).free>=128*1024*1024, "LOW_SCRATCH_SPACE")
    print("CHECKOUT_OK")

def verify_wrapper_and_harden_platform(cli):
    guard(cli is not None, "CLI_MISSING")
    real=Path(cli).resolve(strict=True)
    guard(real.name=="codex.js" and real.parent.name=="bin","NOT_OFFICIAL_WRAPPER")
    digest=hashlib.sha256(native._read(real,65536)).hexdigest()
    guard(digest==native.NPM_WRAPPER_SHA256,"WRAPPER_SHA_MISMATCH")
    package=real.parent.parent
    root=native._metadata(package/"package.json","@openai/codex")
    triple,platform_pkg=native.platform_target()
    version=native.VERSION+"-"+platform_pkg.removeprefix("codex-")
    alias="@openai/"+platform_pkg
    deps=root.get("optionalDependencies")
    guard(type(deps) is dict and deps.get(alias)=="npm:@openai/codex@"+version,
          "ROOT_ALIAS_MISMATCH")
    candidate=None
    for parent in (real.parent,package,*package.parents):
        if parent.name=="node_modules":
            continue
        p=parent/"node_modules"/"@openai"/platform_pkg/"package.json"
        if p.exists() or p.is_symlink():
            candidate=p
            break
    guard(candidate is not None,"OPTIONAL_PACKAGE_MISSING")
    fd=os.open(candidate,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        guard(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid(),
              "PLATFORM_NOT_USER_OWNED_REGULAR")
        mode=stat.S_IMODE(info.st_mode)
        guard(mode in (0o644,0o664),"PLATFORM_MODE_UNEXPECTED")
        raw=os.read(fd,8193)
        guard(len(raw)<=8192,"PLATFORM_METADATA_OVERSIZE")
        meta=json.loads(raw)
        guard(type(meta) is dict and meta.get("name")=="@openai/codex"
              and meta.get("version")==version,"PLATFORM_IDENTITY_MISMATCH")
        if mode==0o664:
            guard(info.st_nlink==1,"PLATFORM_HARDLINK_UNTRUSTED")
            os.fchmod(fd,0o644)
            guard(stat.S_IMODE(os.fstat(fd).st_mode)==0o644,
                  "PLATFORM_MODE_CHANGE_FAILED")
            print("PLATFORM_METADATA_HARDENED")
        else:
            print("PLATFORM_METADATA_ALREADY_SAFE")
    finally:
        os.close(fd)
    # Harden only the vetted installed ELF, never an arbitrary native path.
    harden_native_binary(candidate.parent/"vendor"/triple/"bin/codex",
                         platform_pkg)
    try:
        target,kind=native.select(real)
    except ValueError:
        raise Stop("NATIVE_SELECT_OTHER_TRUST_FAILURE") from None
    guard(kind=="NPM_NATIVE","NOT_VERIFIED_NATIVE_DELTA")
    print("NATIVE_SELECT_OK")
    return real,target

def harden_native_binary(path, platform_pkg):
    """Check native ELF identity before removing only group write permission."""
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        guard(stat.S_ISREG(info.st_mode),"NATIVE_NOT_REGULAR")
        guard(info.st_uid in (0,os.getuid()),"NATIVE_OWNER_UNTRUSTED")
        mode=stat.S_IMODE(info.st_mode)
        guard(mode in (0o700,0o755,0o775),"NATIVE_MODE_UNEXPECTED")
        header=os.read(fd,64)
        machine=62 if platform_pkg=="codex-linux-x64" else 183
        guard(len(header)==64 and header[:6]==b'\x7fELF\x02\x01'
              and int.from_bytes(header[18:20],"little")==machine,
              "NATIVE_ELF_INVALID")
        if mode==0o775:
            guard(info.st_uid==os.getuid() and info.st_nlink==1,
                  "NATIVE_NOT_SAFE_TO_CHMOD")
            os.fchmod(fd,0o755)
            guard(stat.S_IMODE(os.fstat(fd).st_mode)==0o755,
                  "NATIVE_CHMOD_FAILED")
            print("NATIVE_GROUP_WRITE_REMOVED")
        else:
            print("NATIVE_PERMISSIONS_OK")
    finally:
        os.close(fd)

def check_native_version(target):
    watchdog,limiter=shutil.which("timeout"),shutil.which("prlimit")
    guard(bool(watchdog and limiter),"LIMITER_MISSING")
    guard(provider._trusted_cli(Path(watchdog)) and
          provider._trusted_cli(Path(limiter)),"LIMITER_UNTRUSTED")
    env={k:v for k,v in os.environ.items() if k in
         ("HOME","PATH","LANG","LC_ALL","USER","LOGNAME","TMPDIR")}
    r=subprocess.run([watchdog,"--signal=TERM","--kill-after=1","5",
        limiter,"--as=2147483648","--cpu=60","--fsize=1048576",
        "--nofile=64","--",str(target),"--version"],
        env=env,cwd=tempfile.gettempdir(),stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=7)
    guard(r.returncode==0 and r.stdout.strip()==b"codex-cli 0.160.1",
          "NATIVE_VERSION_MISMATCH")
    print("NATIVE_VERSION_OK")

def mark_one_model_attempt(expected):
    state=Path.home()/".local"/"state"/"jotasks-host-acceptance"
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    s=state.stat()
    guard(not state.is_symlink() and s.st_uid==os.getuid() and
          stat.S_IMODE(s.st_mode)==0o700,"UNTRUSTED_ATTEMPT_DIRECTORY")
    # PR44 has already used its authorized real-model attempt on jo-operator.
    # An updated commit must not silently reset the one-shot budget.
    if any(entry.name.startswith("pr44-") and entry.name.endswith(".started")
           for entry in state.iterdir()):
        raise Stop("MODEL_ALREADY_ATTEMPTED")
    marker=state/"pr44-model-attempt.started"
    try:
        fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
    except FileExistsError:
        raise Stop("MODEL_ALREADY_ATTEMPTED") from None
    try:
        os.write(fd,b"One bounded read-only model acceptance attempt claimed.\n")
        os.fsync(fd)
    finally:
        os.close(fd)
    print("MODEL_ONE_SHOT_CLAIMED")

def main(argv):
    guard(len(argv)==3 and argv[2]=="--run-once",
          "EXPECTED_SHA_AND_RUN_ONCE_REQUIRED")
    sha=argv[1]
    verify_checkout(sha)
    real,target=verify_wrapper_and_harden_platform(shutil.which("codex"))
    check_native_version(target)
    mark_one_model_attempt(sha)
    with tempfile.TemporaryDirectory(prefix="jotasks-pr44-acceptance-") as root:
        os.chmod(root,0o700)
        receipt=provider.run_readonly_probe(
            cli_path=real,scratch_root=Path(root),timeout_seconds=60)
    safe={k:getattr(receipt,k) for k in (
        "status","reason","launch_kind","child_exit_class","stdout_bytes",
        "stderr_bytes","jsonl_events","input_tokens","cached_input_tokens",
        "output_tokens")}
    print("RECEIPT",json.dumps(safe,sort_keys=True))
    guard(receipt.status=="SUCCEEDED" and receipt.reason=="VERIFIED_READONLY"
          and receipt.launch_kind=="NPM_NATIVE","HOST_ACCEPTANCE_NOT_PASSED")
    print("HOST_ACCEPTANCE_SUCCEEDED")

if __name__=="__main__":
    try:
        main(sys.argv)
    except (Stop,ValueError,OSError,subprocess.CalledProcessError,
            subprocess.TimeoutExpired) as exc:
        reason=str(exc) if isinstance(exc,Stop) else type(exc).__name__
        print("STOP:",reason)
        sys.exit(1)
