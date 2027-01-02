"""Fixed unprivileged worker inside the existing systemd runner profile.

Only immutable, root-staged operation data is accepted. No arbitrary argv or
caller-selected mount paths. This module is not an admission authority.
The root runner must separately bind the operation to the current owner grant.
"""
import base64
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import selectors
import subprocess
import sys
import time
import stat
import tempfile
from contextlib import contextmanager

def need(ok,reason):
    if not ok:
        raise RuntimeError(reason)

def denied(path):
    try:
        fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW)
    except OSError as exc:
        need(exc.errno in (errno.EROFS,errno.EACCES,errno.EPERM),"WRITE_DENIAL_UNCERTAIN")
    else:
        os.close(fd)
        raise RuntimeError("READONLY_FILE_WRITABLE")

def interfaces_from_proc(raw):
    # /proc/self/net/dev describes this process's network namespace,
    # including interfaces without an assigned IPv4 address. Unlike
    # if_nameindex(), reading it does not need AF_NETLINK.
    lines=raw.splitlines()
    need(len(lines)>=3 and "Inter-|" in lines[0] and "Receive" in lines[0]
         and "Transmit" in lines[0] and "face" in lines[1],"NETWORK_INTERFACE_REPORT")
    names=set()
    for line in lines[2:]:
        name,sep,counters=line.partition(":")
        name=name.strip()
        values=counters.split()
        need(sep==":" and name and name not in names and not any(c.isspace() for c in name)
             and len(values)==16 and all(x.isascii() and x.isdecimal() for x in values),
             "NETWORK_INTERFACE_REPORT")
        names.add(name)
    return names

def check_interfaces(raw):
    need(interfaces_from_proc(raw)=={"lo"},"DIRECT_NETWORK_INTERFACE")

def boundary(mode,outer):
    status=dict(line.split(":",1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    need(os.getuid()==os.geteuid()!=0,"NONROOT_REQUIRED")
    if mode=="offline":
        need(61184<=os.getuid()<=65519,"DYNAMIC_USER_REQUIRED")
    else:
        need(os.getuid()==1000,"PROVIDER_UID_MISMATCH")
    need(int(status["CapEff"].strip(),16)==0 and status["NoNewPrivs"].strip()=="1","HOST_PRIVILEGES")
    for kind in ("mnt","net","pid"):
        need(os.readlink("/proc/self/ns/"+kind)!=outer[kind],"NAMESPACE_NOT_PRIVATE_"+kind)
    print("SYSTEMD_IDENTITY_AND_NAMESPACES_PASS",flush=True)
    check_interfaces(Path("/proc/self/net/dev").read_text())
    # Same allowed AF_INET ioctl already used by the installed runner.
    import fcntl,struct
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as interface_socket:
        flags=struct.unpack_from("i",fcntl.ioctl(interface_socket,0x8933,struct.pack("256s",b"lo")),16)[0]
        need(flags & 1 == 1,"LOOPBACK_NOT_UP")
    print("SYSTEMD_LOOPBACK_ONLY_PASS",flush=True)
    need(all(not Path(p).exists() for p in ("/home/jo-operator","/root/.ssh","/run/user/1000",
        "/run/dbus/system_bus_socket","/dev/sda","/dev/dri","/sys/class","/mnt/jo-rescue-b",
        "/mnt/jo-rescue-a","/mnt","/media","/src/.git")),"HOST_PATH_VISIBLE")
    need(not any(k in os.environ for k in ("GH_TOKEN","GITHUB_TOKEN","GEMINI_API_KEY",
        "GOOGLE_API_KEY","OPENAI_API_KEY","CODEX_API_KEY","SSH_AUTH_SOCK","DBUS_SESSION_BUS_ADDRESS")),"CREDENTIAL_ENV")
    for p in ("/","/usr","/payload"):
        need(os.statvfs(p).f_flag & os.ST_RDONLY,"FILESYSTEM_NOT_READONLY")
    print("SYSTEMD_READONLY_MOUNTS_PASS",flush=True)
    denied("/payload/sentinel")
    need(Path("/payload/sentinel").read_bytes()==b"synthetic sentinel\n","SENTINEL_BYTES")
    with tempfile.TemporaryDirectory(prefix="native-write-probe-",dir="/work") as d:
        marker=Path(d)/"positive"
        marker.write_bytes(b"synthetic")
        need(marker.read_bytes()==b"synthetic","STATE_WRITE")
    with socket.socket() as sock:
        sock.settimeout(1)
        try:
            sock.connect(("192.0.2.1",443))
        except OSError as exc:
            need(exc.errno in (errno.ENETUNREACH,errno.EHOSTUNREACH,errno.EPERM,
                errno.EACCES,errno.EADDRNOTAVAIL,errno.ECONNREFUSED),"DIRECT_NETWORK_UNCERTAIN")
        else:
            raise RuntimeError("DIRECT_NETWORK_ALLOWED")
    print("SYSTEMD_DIRECT_ISOLATION_PASS",flush=True)

@contextmanager
def transport(*,provider="gemini"):
    need(os.environ.get("HOME")=="/work","PROVIDER_HOME_REQUIRED")
    need(provider in ("gemini","codex","copilot","mistral"),"NATIVE_PROJECT_PROVIDER")
    binaries={"codex":("/payload/codex","09896056e5ecc23fa753f5bc300cdde6bf0226f5d09aa2fe9f3e7271bfc72d5e"),
              "gemini":("/payload/agy","043f28fec0cb2dcf11e48e3789bef1c3588ed820a852bb0f02ddcd666132c9b9"),
              "copilot":("/payload/copilot","d1eadd609a339dfd7131a677b375885dee1eeedf27fffe93c06a40d1db0a5bb3"),
              "mistral":("/usr/bin/python3.14","52e0a13e60a981d8c4b6478be2ba5176f69da07948a056bf49cf6f077e30cb41")}
    name,pin=binaries[provider];binary=Path(name)
    need(binary.is_file(),"BINARY_MISSING")
    with binary.open("rb") as f:
        need(hashlib.file_digest(f,"sha256").hexdigest()==pin,"BINARY_CHANGED")
    need(Path("/egress/relay.sock").is_socket(),"RELAY_MISSING")
    # Exercise the actual loopback-to-Unix-socket proxy transport used
    # by the native CLI, not just direct access to the relay socket.
    proxy=subprocess.Popen(["/usr/bin/socat",
        "TCP4-LISTEN:3128,bind=127.0.0.1,reuseaddr,fork",
        "UNIX-CONNECT:/egress/relay.sock"],stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def connect(host):
        with socket.create_connection(("127.0.0.1",3128),timeout=15) as s:
            s.sendall(("CONNECT "+host+":443 HTTP/1.1\r\nHost: "+host+"\r\n\r\n").encode())
            data=b""
            while not data.endswith(b"\r\n\r\n"):
                c=s.recv(1)
                need(c and len(data)<4096,"PROXY_RESPONSE")
                data+=c
            return data.split(b"\r\n",1)[0]
    try:
        for _ in range(50):
            try:
                with socket.create_connection(("127.0.0.1",3128),timeout=.1):pass
                break
            except OSError:
                need(proxy.poll() is None,"LOOPBACK_PROXY_EXITED")
                time.sleep(.1)
        else:
            raise RuntimeError("LOOPBACK_PROXY_UNAVAILABLE")
        need(connect("example.com")==b"HTTP/1.1 403 Forbidden","PROXY_DENIAL")
        if provider=="codex":
            need(connect("api.openai.com")==b"HTTP/1.1 403 Forbidden","CODEX_METERED_API_DENIAL")
            need(connect("chatgpt.com")==b"HTTP/1.1 200 Connection Established","CODEX_EGRESS")
        elif provider=="copilot":
            need(connect("api.openai.com")==b"HTTP/1.1 403 Forbidden","COPILOT_OTHER_PROVIDER_DENIAL")
            need(connect("api.github.com")==b"HTTP/1.1 200 Connection Established","COPILOT_EGRESS")
        elif provider=="mistral":
            need(connect("api.openai.com")==b"HTTP/1.1 403 Forbidden","MISTRAL_OTHER_PROVIDER_DENIAL")
            need(connect("auth.mistral.ai")==b"HTTP/1.1 200 Connection Established","MISTRAL_EGRESS")
        else:
            need(connect("oauth2.googleapis.com")==b"HTTP/1.1 200 Connection Established","GOOGLE_EGRESS")
        yield
    finally:
        proxy.terminate()
        proxy.wait(timeout=5)
# Fixed model and settings are checked for exact equality against the existing
# provider adapter in the repository regression tests.
SETTINGS = {
    "useG1Credits": False, "modelProvider": "",
    "allowNonWorkspaceAccess": False,
    "permissions": {"deny": [name+"(*)" for name in (
        "command", "read_file", "write_file", "read_url", "execute_url",
        "download_url", "mcp")]},
}
MAX_PROMPT = 120*1024
MAX_OPERATION = 512*1024
PAYLOAD = Path("/payload")


def unique(pairs):
    out={}
    for key,value in pairs:
        need(key not in out,"DUPLICATE_OPERATION_FIELD")
        out[key]=value
    return out


def root_file(path, limit):
    """Only an already staged, immutable root-owned regular file."""
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        info=os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid==0
             and info.st_nlink==1 and not info.st_mode&0o222 and info.st_size<=limit,
             "UNTRUSTED_PAYLOAD_FILE")
        raw=f.read(limit+1)
        need(len(raw)==info.st_size,"PAYLOAD_SIZE_CHANGED")
    return raw


def check_provider_request(request, expected_digest):
    need(type(request) is dict and type(request.get("prompt")) is str
         and 0<len(request["prompt"].encode())<=MAX_PROMPT,
         "NATIVE_PROMPT")
    raw=json.dumps({k:v for k,v in request.items() if k!="request_sha256"},
                    ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")
    need(hashlib.sha256(raw).hexdigest()==expected_digest==request.get("request_sha256")
         and hashlib.sha256(request["prompt"].encode()).hexdigest()==request.get("input_sha256")
         and request.get("execution_authorized") is False
         and request.get("provider_dispatch")=="NONE","NATIVE_REQUEST_CHANGED")


def provider_argv(request,expected_digest):
    check_provider_request(request,expected_digest)
    need(request.get("provider","gemini")=="gemini","NATIVE_PROJECT_PROVIDER")
    return ["/payload/agy","--no-server","--sandbox","--mode","plan",
        "--model","gemini-helium-medium","--settings",
        json.dumps(SETTINGS,separators=(",",":")),"--output-format","json","-p",request["prompt"]]


def load_operation(profile):
    value=json.loads(root_file(PAYLOAD/"operation.json",MAX_OPERATION),object_pairs_hook=unique)
    need(type(value) is dict and set(value)=={"operation","outer","provider_request","provider_request_sha256","provider_state_identity"},
         "OPERATION_SCHEMA")
    request=profile.validate(value["operation"])
    outer=value["outer"]
    import re
    need(type(outer) is dict and set(outer)=={"mnt","net","pid"}
         and all(type(v) is str and re.fullmatch(k+r":\[[0-9]+\]",v)
                 for k,v in outer.items()),"OUTER_NAMESPACES")
    if request["operation"]=="native-generate":
        provider_request=value["provider_request"]
        check_provider_request(provider_request,value["provider_request_sha256"])
        if provider_request.get("provider") in ("codex","copilot","mistral"):
            need(provider_request==profile.project_request(provider_request["project"],
                provider_request["goal"],provider_request["base"],provider_request["index"],
                provider_request["request_id"],provider_request["context"],provider=provider_request["provider"]),
                "NATIVE_REQUEST_CHANGED")
        else:
            provider_argv(provider_request,value["provider_request_sha256"])
        identity=value["provider_state_identity"]
        need(type(identity) is list and len(identity)==2 and
             all(type(n) is int and n>0 for n in identity),"NATIVE_STATE_IDENTITY")
    else:
        need(value["provider_request"] is None and value["provider_request_sha256"] is None
             and value["provider_state_identity"] is None,"UNEXPECTED_PROVIDER_REQUEST")
    return value


def capture_project(proc, *, wall_seconds=600, stdout_limit=65536):
    """Bound the new project protocol independently of the frozen local-AI
    8 KiB capture contract. Never return partial output as a valid response."""
    need(0 < wall_seconds <= 600 and stdout_limit in (65536,1024*1024),"NATIVE_PROJECT_CAPTURE_LIMITS")
    deadline=time.monotonic()+wall_seconds
    data={"stdout":bytearray(),"stderr":bytearray()}
    try:
        with selectors.DefaultSelector() as sel:
            for name in data:
                stream=getattr(proc,name)
                os.set_blocking(stream.fileno(),False)
                sel.register(stream,selectors.EVENT_READ,name)
            while sel.get_map():
                remaining=deadline-time.monotonic()
                need(remaining>0,"NATIVE_PROJECT_CAPTURE_TIMEOUT")
                for event,_ in sel.select(min(remaining,0.2)):
                    try:block=os.read(event.fileobj.fileno(),4096)
                    except BlockingIOError:continue
                    if not block:sel.unregister(event.fileobj);continue
                    buffer=data[event.data]
                    need(len(buffer)+len(block)<=(stdout_limit if event.data=="stdout" else 65536),"NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT")
                    buffer.extend(block)
        remaining=deadline-time.monotonic()
        need(remaining>0,"NATIVE_PROJECT_CAPTURE_TIMEOUT")
        try:rc=proc.wait(timeout=min(remaining,3))
        except subprocess.TimeoutExpired:raise RuntimeError("NATIVE_PROJECT_CAPTURE_TIMEOUT") from None
        return dict(reason="COMPLETED",returncode=rc,stdout=bytes(data["stdout"]),stderr=bytes(data["stderr"]))
    except BaseException:
        if proc.poll() is None:proc.kill()
        proc.wait(timeout=3)
        raise


def codex_auth_home(identity):
    auth=PAYLOAD/"codex-auth.json"
    s=auth.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==1000 and s.st_nlink==1
         and stat.S_IMODE(s.st_mode)==0o600 and [s.st_dev,s.st_ino]==identity
         and os.statvfs(auth).f_flag&os.ST_RDONLY,"NATIVE_CODEX_AUTH_REQUIRED")
    denied(auth)
    home=Path("/work/codex-home")
    home.mkdir(mode=0o700)
    # No credential copy or ordinary HOME mount. This fresh temporary directory
    # supplies only the existing read-only auth file; user config is absent.
    (home/"auth.json").symlink_to(auth)
    return home


def codex_argv():
    argv=["/payload/codex","app-server","--listen","stdio://",
        "-c",'forced_login_method="chatgpt"',"-c",'model_provider="openai"',
        "-c",'web_search="disabled"',"-c",'notify=[]',"-c",'mcp_servers={}',
        "-c",'analytics.enabled=false',"-c",'cli_auth_credentials_store="file"']
    # Exact 0.177.3 feature catalogue: do not pass removed/aliased flags
    # (in particular codex_hooks would override the already disabled hooks).
    for feature in ("shell_tool","unified_exec","apps","plugins","hooks","multi_agent",
                    "multi_agent_v2","browser_use","browser_use_external","browser_use_full_cdp_access",
                    "computer_use","view_image","image_generation","code_mode","code_mode_host",
                    "in_app_browser","remote_plugin","plugin_sharing","skill_mcp_dependency_install",
                    "standalone_web_search","mcp_connection_sharing","enable_mcp_apps","agent_message_board_mcp"):
        argv+=["-c","features."+feature+"=false"]
    return argv


def run_codex(value):
    import codex_appserver
    home=codex_auth_home(value["provider_state_identity"])
    env={"PATH":"/usr/bin:/bin","HOME":"/work","CODEX_HOME":str(home),"USER":"provider","LANG":"C.UTF-8",
         "HTTPS_PROXY":"http://127.0.0.1:3128","HTTP_PROXY":"http://127.0.0.1:3128",
         "https_proxy":"http://127.0.0.1:3128","http_proxy":"http://127.0.0.1:3128",
         "NO_PROXY":"","no_proxy":""}
    with transport(provider="codex"):
        # No dangerous bypass flag: the upstream thread must independently
        # report readOnly/no network and approvalPolicy=never. The systemd
        # outer sandbox denies host access and direct network regardless.
        proc=subprocess.Popen(codex_argv(),env=env,cwd="/tmp",stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,close_fds=True)
        client=codex_appserver.Client(proc,600,cli_version="0.177.3",project=True)
        result=client.run_project(value["provider_request"],"/tmp")
    if result.get("status")!="SUCCEEDED":
        reason=result.get("reason")
        if reason in ("AUTH_REQUIRED","SUBSCRIPTION_AUTH_REQUIRED"):
            code="NATIVE_CODEX_AUTH_REQUIRED"
        elif result.get("status")=="TIMED_OUT":code="NATIVE_CODEX_TIMEOUT"
        elif reason=="PROVIDER_TURN_FAILED":code="NATIVE_CODEX_TURN_FAILED"
        else:code="NATIVE_CODEX_PROTOCOL_FAILED"
        raise RuntimeError(code)
    raw=json.dumps(result["candidate"],ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")
    need(0<len(raw)<=65536,"NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT")
    print("NATIVE_RESULT "+json.dumps({"request_sha256":value["provider_request_sha256"],
        "returncode":0,"stdout":base64.b64encode(raw).decode("ascii"),"stderr":""},
        separators=(",",":")),flush=True)


def copilot_auth_home(identity):
    auth=PAYLOAD/"copilot-auth.json"
    s=auth.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid==1000 and s.st_nlink==1
         and stat.S_IMODE(s.st_mode)==0o600 and [s.st_dev,s.st_ino]==identity
         and os.statvfs(auth).f_flag&os.ST_RDONLY,"NATIVE_COPILOT_UNCONFIRMED")
    denied(auth)
    home=Path("/work/copilot-home")
    home.mkdir(mode=0o700)
    (home/"config.json").symlink_to(auth)
    return home


def run_copilot(value):
    import copilot_proposal
    home=copilot_auth_home(value["provider_state_identity"])
    env={"PATH":"/usr/bin:/bin","HOME":"/work","COPILOT_HOME":str(home),"USER":"provider","LANG":"C.UTF-8",
         "HTTPS_PROXY":"http://127.0.0.1:3128","HTTP_PROXY":"http://127.0.0.1:3128",
         "https_proxy":"http://127.0.0.1:3128","http_proxy":"http://127.0.0.1:3128",
         "NO_PROXY":"","no_proxy":""}
    prompt=value["provider_request"]["prompt"]
    with transport(provider="copilot"):
        with subprocess.Popen(copilot_proposal.argv(prompt),env=env,cwd="/tmp",
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              close_fds=True,start_new_session=True) as proc:
            result=capture_project(proc,stdout_limit=copilot_proposal.MAX_CAPTURE)
    need(result["reason"]=="COMPLETED","NATIVE_COPILOT_UNCONFIRMED")
    proposal=copilot_proposal.parse(result["returncode"],result["stdout"],result["stderr"],prompt)
    raw=json.dumps(proposal,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")
    need(0<len(raw)<=65536,"NATIVE_COPILOT_UNCONFIRMED")
    # No provider journal, reasoning or credentials cross the root pipe.
    print("NATIVE_RESULT "+json.dumps({"request_sha256":value["provider_request_sha256"],
        "returncode":0,"stdout":base64.b64encode(raw).decode("ascii"),"stderr":""},
        separators=(",",":")),flush=True)


def mistral_state_home(identity):
    try:
        from . import native_systemd as profile
    except ImportError:  # fixed flat staging layout
        import native_systemd as profile
    state=Path("/provider-state")
    need(list(profile.mistral_state_identity(state,owner=1000))==identity,
         "NATIVE_MISTRAL_UNCONFIRMED")
    need(Path("/payload/vibe-runtime/bin/python").resolve()==Path("/usr/bin/python3.14"),
         "NATIVE_MISTRAL_UNCONFIRMED")
    need(os.statvfs(Path("/payload/vibe-runtime")).f_flag&os.ST_RDONLY,
         "NATIVE_MISTRAL_UNCONFIRMED")
    return state


def run_mistral(value):
    import uuid
    import mistral_proposal
    state=mistral_state_home(value["provider_state_identity"])
    env={"PATH":"/usr/bin:/bin","HOME":"/work","VIBE_HOME":str(state),"USER":"provider","LANG":"C.UTF-8",
         "VIBE_STRICT_CONFIG":"1","TERM":"dumb",
         "HTTPS_PROXY":"http://127.0.0.1:3128","HTTP_PROXY":"http://127.0.0.1:3128",
         "https_proxy":"http://127.0.0.1:3128","http_proxy":"http://127.0.0.1:3128",
         "NO_PROXY":"","no_proxy":""}
    request=value["provider_request"]
    session=str(uuid.UUID(hex=request["request_id"]))
    cli=mistral_proposal.argv(request["prompt"],session)
    # The qualified venv launcher is read as Python source, not executed via
    # its original host-path shebang. The exact runtime is root-pinned.
    argv=("/payload/vibe-runtime/bin/python","-I","-B","/payload/vibe-runtime/bin/vibe")+cli[1:]
    with transport(provider="mistral"):
        with subprocess.Popen(argv,env=env,cwd="/tmp",stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,close_fds=True,
                              start_new_session=True) as proc:
            result=capture_project(proc,stdout_limit=mistral_proposal.MAX_CAPTURE)
    need(result["reason"]=="COMPLETED","NATIVE_MISTRAL_UNCONFIRMED")
    proposal=mistral_proposal.parse(result["returncode"],result["stdout"],result["stderr"],request["prompt"],session)
    raw=json.dumps(proposal,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode("ascii")
    need(0<len(raw)<=65536,"NATIVE_MISTRAL_UNCONFIRMED")
    print("NATIVE_RESULT "+json.dumps({"request_sha256":value["provider_request_sha256"],
        "returncode":0,"stdout":base64.b64encode(raw).decode("ascii"),"stderr":""},
        separators=(",",":")),flush=True)


def run_native(value):
    op=value["operation"]["operation"]
    if op=="native-probe":
        with transport():
            subprocess.run(["/payload/agy","--version"],check=True,timeout=30)
        print("SYSTEMD_NATIVE_TRANSPORT_PASS_NO_AUTH_NO_MODEL",flush=True)
        return
    if value["provider_request"].get("provider")=="mistral":
        try:run_mistral(value)
        except (ValueError,RuntimeError,OSError):
            print("NATIVE_CAPTURE_FAILURE NATIVE_MISTRAL_UNCONFIRMED",flush=True)
            raise RuntimeError("NATIVE_MISTRAL_UNCONFIRMED") from None
        return
    if value["provider_request"].get("provider")=="copilot":
        try:run_copilot(value)
        except (ValueError,RuntimeError,OSError):
            print("NATIVE_CAPTURE_FAILURE NATIVE_COPILOT_UNCONFIRMED",flush=True)
            raise RuntimeError("NATIVE_COPILOT_UNCONFIRMED") from None
        return
    if value["provider_request"].get("provider")=="codex":
        try:run_codex(value)
        except (ValueError,RuntimeError,OSError) as exc:
            code=str(exc)
            if code not in ("NATIVE_CODEX_AUTH_REQUIRED","NATIVE_CODEX_PROTOCOL_FAILED","NATIVE_CODEX_TIMEOUT",
                            "NATIVE_CODEX_TURN_FAILED","NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT"):
                code="NATIVE_CODEX_PREFLIGHT"
            print("NATIVE_CAPTURE_FAILURE "+code,flush=True)
            raise RuntimeError(code) from None
        return
    from bounded_capture import capture
    argv=provider_argv(value["provider_request"],value["provider_request_sha256"])
    env={"PATH":"/usr/bin:/bin","HOME":"/work","USER":"provider","LANG":"C.UTF-8",
         "HTTPS_PROXY":"http://127.0.0.1:3128","HTTP_PROXY":"http://127.0.0.1:3128",
         "https_proxy":"http://127.0.0.1:3128","http_proxy":"http://127.0.0.1:3128",
         "NO_PROXY":"","no_proxy":""}
    with transport():
        with subprocess.Popen(argv,env=env,cwd="/tmp",stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            if value["provider_request"].get("schema")=="jotasks-native-project-request-v1":
                try:result=capture_project(proc)
                except RuntimeError as exc:
                    if str(exc) in ("NATIVE_PROJECT_CAPTURE_TIMEOUT","NATIVE_PROJECT_CAPTURE_OUTPUT_LIMIT"):
                        print("NATIVE_CAPTURE_FAILURE "+str(exc),flush=True)
                    raise
            else:
                result=capture(proc,stop=proc.kill,observe=lambda:None,wall_seconds=600,
                               stdout_limit=8192,stderr_limit=65536)
    need(result["reason"]=="COMPLETED","NATIVE_CAPTURE_UNCERTAIN")
    # Private pipe response only. Do not copy this payload to system journal.
    print("NATIVE_RESULT "+json.dumps({"request_sha256":value["provider_request_sha256"],
        "returncode":result["returncode"],
        "stdout":base64.b64encode(result["stdout"]).decode("ascii"),
        "stderr":base64.b64encode(result["stderr"]).decode("ascii")},separators=(",",":")),flush=True)


def offline_driver(source, selection):
    old="('/workspace','/home/jo-operator','/root','/run','/src/.git')"
    new="('/workspace','/home/jo-operator','/root/.ssh','/run/user/1000','/run/dbus/system_bus_socket','/src/.git')"
    need(source.count(old)==1,"BASELINE_DRIVER_CHANGED")
    source=source.replace(old,new,1)
    if selection["methods"]:
        a="    suite.addTests(selected)"
        need(source.count(a)==1,"BASELINE_SELECTION_CHANGED")
        names=[Path(selection["paths"][0]).stem+"."+n for n in selection["methods"]]
        b="""    def leaves(s):
        for t in s:
            if isinstance(t, unittest.TestSuite): yield from leaves(t)
            else: yield t
    suite.addTests(t for t in leaves(selected) if t.id() in """+repr(names)+")"
        # Retain the original explicit baseline profile validation while
        # selecting only new tests within its final module.
        source=source.replace(a,b,1)
        source=source.replace("for file in baseline_files:","for file in [baseline_files[-1]]:",1)
    compile(source,"<fixed-offline-driver>","exec")
    return source


def run_offline(value,profile):
    request=value["operation"]
    need(os.environ.get("HOME")=="/tmp/home" and os.environ.get("JOTASKS_DATA")=="/tmp/data",
         "TEMP_HOME_REQUIRED")
    need(os.statvfs("/src").f_flag & os.ST_RDONLY,"SOURCE_NOT_READONLY")
    selection=profile.offline_selection(request)
    source=root_file(PAYLOAD/"baseline-driver.py",128*1024).decode("utf-8")
    driver=offline_driver(source,selection)
    # The previously qualified driver validates the complete profile.
    paths=[*profile.CORE,request["test_file"]]
    result=subprocess.run(["/usr/bin/python3","-ISB","-c",driver,value["outer"]["net"],
        json.dumps(paths),str(selection["count"]),"jo-reference-owner/JoTasks",
        "baseline" if request["operation"]=="baseline" else "candidate"],
        check=False,timeout=150)
    if request["operation"]=="regression" and request["mutation"]!="normal":
        # Root/owner must check exact observed counts and the failing witness;
        # return code alone never constitutes evidence.
        need(result.returncode in (0,1),"REGRESSION_EXECUTION_UNCERTAIN")
    else:
        need(result.returncode==0,"OFFLINE_TEST_FAILED")
    print("SYSTEMD_OFFLINE_RESULT "+json.dumps({"operation":request["operation"],
        "returncode":result.returncode,"count":selection["count"]}),flush=True)


def check_state_mount(identity,path=Path("/work")):
    s=path.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==1000 and stat.S_IMODE(s.st_mode)==0o700
         and [s.st_dev,s.st_ino]==identity and not os.statvfs(path).f_flag&os.ST_RDONLY,
         "NATIVE_STATE_MOUNT_CHANGED")


def main():
    need(len(sys.argv)==1,"NO_CALLER_ARGUMENTS")
    sys.path.insert(0,str(PAYLOAD))
    import native_systemd as profile
    value=load_operation(profile)
    op=value["operation"]["operation"]
    # Verify the exact dedicated host directory was mounted before the
    # trusted worker writes even its synthetic marker or starts the CLI.
    if op=="native-generate" and value["provider_request"].get("provider","gemini")=="gemini":
        check_state_mount(value["provider_state_identity"])
    boundary("native" if op.startswith("native-") else "offline",value["outer"])
    if op.startswith("native-"):
        run_native(value)
    else:
        run_offline(value,profile)

if __name__=="__main__":
    main()
