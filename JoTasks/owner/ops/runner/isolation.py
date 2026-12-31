"""Reviewed runner isolation primitives extracted from the successful pr3 audit.
No consumed installer/activation/watch/main path is included or executable.
Only a root-installed copy may launch workers; tokens remain on anonymous pipes.
"""
from contextlib import closing
import hashlib, ipaddress, json, os, pathlib, re, select, shutil, signal, socket
import socketserver, stat, subprocess, sys, tarfile, threading, time
P=pathlib.Path
BASE=P('/run/jotasks-runner/session')
UNIT='jtci990000000007-auto'
REPO='jo-reference-owner/jotasks-reference-smoke'
RID=990000000007
HEAD='d71e825f868e7e878ef3b00307ede5cd6ce2baaf'
LABEL='jtci-990000000007-20261023'
NAME='jo-operator-isolated-auto-990000000007'
BASE_REF='main'

def configure_session(value):
    global BASE,UNIT,HEAD,LABEL,NAME,BASE_REF
    if (type(value) is not dict or set(value)!={'task_id','parent_sha'}
        or type(value['task_id']) is not str or not re.fullmatch('[0-9a-f]{32}',value['task_id'])
        or type(value['parent_sha']) is not str or not re.fullmatch('[0-9a-f]{40}',value['parent_sha'])):
        raise ValueError('SESSION_PROFILE_SCOPE')
    task=value['task_id'];HEAD=value['parent_sha'];BASE_REF='ci-repeatable-v1'
    BASE=P('/run/jotasks-runner/session-'+task)
    UNIT='jtci990000000007-'+task
    LABEL='jtci-990000000007-repeatable-v1'
    NAME='jo-operator-isolated-'+task

TAR_DIGEST='fd0d62eed19efd3e115aa1be44160f89d777cd1e6d6d8eb0ce7c8bdc879f59e2'
DIGEST='08e9ccb3604d2462c24b5e33604dc30810296ca15cc65f23cffd4317eb144c37'
ALLOW={'github.com','api.github.com','codeload.github.com','results-receiver.actions.githubusercontent.com','productionresultssa6.blob.core.windows.net'}

def allowed(host):
    return host in ALLOW or (host.endswith('.actions.githubusercontent.com') and host[:-len('.actions.githubusercontent.com')].replace('-','').replace('.','').isalnum())

def authority(line):
    parts=line.split()
    if len(parts)!=3 or parts[0]!=b'CONNECT' or parts[2]!=b'HTTP/1.1': raise ValueError('CONNECT_ONLY')
    host,port=parts[1].decode('ascii').split(':')
    if port!='443' or host!=host.lower() or not allowed(host): raise ValueError('EGRESS_DENIED')
    return host

def relay(a,b):
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        ready,_,_=select.select([a,b],[],[],1)
        for source in ready:
            data=source.recv(65536)
            if not data:return
            (b if source is a else a).sendall(data)

class TunnelPool:
    """One bounded relay thread for all established tunnels; no payload logging."""
    def __init__(self,limit=16,ttl=90):
        self.limit=limit;self.ttl=ttl;self.pending=[];self.count=0
        self.lock=threading.Lock();self.stopping=threading.Event()
        self.thread=threading.Thread(target=self.loop,daemon=True);self.thread.start()
    def add(self,a,b):
        # Duplicates own the connection after BaseRequestHandler returns.
        with self.lock:
            if self.count>=self.limit or self.stopping.is_set():raise ValueError('TUNNEL_LIMIT')
            x=a.dup()
            try:y=b.dup()
            except Exception:x.close();raise
            x.setblocking(False);y.setblocking(False)
            self.pending.append(([x,y],[bytearray(),bytearray()],[False,False],time.monotonic()+self.ttl,[False,False]))
            self.count+=1
    def loop(self):
        pairs=[]
        try:
            while not self.stopping.is_set():
                with self.lock:pairs.extend(self.pending);self.pending=[]
                reads=[];writes=[]
                for sockets,buffers,eof,deadline,sent_eof in pairs:
                    for i,s in enumerate(sockets):
                        if not eof[i] and len(buffers[1-i])<65536:reads.append(s)
                        if buffers[i]:writes.append(s)
                ready_r,ready_w,_=select.select(reads,writes,[],.05)
                keep=[]
                for pair in pairs:
                    sockets,buffers,eof,deadline,sent_eof=pair;failed=time.monotonic()>=deadline
                    try:
                        for i,s in enumerate(sockets):
                            if s in ready_w and buffers[i]:
                                try:n=s.send(buffers[i]);del buffers[i][:n]
                                except BlockingIOError:pass
                            if s in ready_r:
                                try:data=s.recv(min(16384,65536-len(buffers[1-i])))
                                except BlockingIOError:continue
                                if data:buffers[1-i].extend(data)
                                else:eof[i]=True
                        for i in (0,1):
                            if eof[i] and not buffers[1-i] and not sent_eof[i]:
                                sockets[1-i].shutdown(socket.SHUT_WR);sent_eof[i]=True
                        failed=failed or (all(eof) and not any(buffers))
                    except OSError:failed=True
                    if failed:
                        for s in sockets:s.close()
                        with self.lock:self.count-=1
                    else:keep.append(pair)
                pairs=keep
        finally:
            with self.lock:pairs.extend(self.pending);self.pending=[];self.count=0
            for sockets,_,_,_,_ in pairs:
                for s in sockets:s.close()
    def close(self):
        self.stopping.set();self.thread.join(timeout=2)

class HandoffServer:
    def shutdown_request(self,request):
        # shutdown(SHUT_WR) affects dup sockets too. Close only this owner.
        self.close_request(request)

def service_identity(role):
    uid,gid=os.getuid(),os.getgid()
    if not 61184<=uid<=65519 or gid!=uid:raise ValueError('DYNAMIC_IDENTITY_REQUIRED')
    return {'role':role,'uid':uid,'gid':gid}

def audit_host(value):
    return value if isinstance(value,str) and len(value)<=253 and re.fullmatch(r'[a-z0-9][a-z0-9.-]*',value) else 'invalid'

def proxy(wait_for_owner=False):
    if wait_for_owner:
        # Report from inside the actual interpreter, after identity/namespace setup.
        print(json.dumps(service_identity('proxy')),flush=True)
        until=time.monotonic()+30
        while not P("/ipc/proxygo").exists():
            if time.monotonic()>until:raise ValueError("PROXY_OWNERSHIP_TIMEOUT")
            time.sleep(.1)
    counts={};counts_lock=threading.Lock();tunnels=TunnelPool()
    def note(host,outcome):
        key=(audit_host(host),outcome)
        with counts_lock:
            if key not in counts and len(counts)>=64:return
            counts[key]=min(counts.get(key,0)+1,10000)
            data={'schema':'jtci-egress-counts-v1','counts':[{'host':k[0],'outcome':k[1],'count':v} for k,v in sorted(counts.items())]}
            temp=P('/ipc/egress-summary.tmp');temp.write_text(json.dumps(data));temp.chmod(0o600)
            os.replace(temp,'/ipc/egress-summary.json')
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            upstream=None;candidate='invalid'
            try:
                import struct
                _,uid,_=struct.unpack('3i',self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid!=int(P('/ipc/allowed').read_text()):return
                self.request.settimeout(8);data=b''
                while b'\r\n\r\n' not in data:
                    data+=self.request.recv(1)
                    if len(data)>4096:raise ValueError('HEADER_LIMIT')
                first=data.split(b'\r\n',1)[0]
                parts=first.split()
                if len(parts)>1:candidate=audit_host(parts[1].decode('ascii',errors='ignore').split(':',1)[0])
                host=authority(first)
                answers=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
                if not answers or any(not ipaddress.ip_address(x[4][0]).is_global for x in answers):raise ValueError('PRIVATE_IP')
                # Connect to the checked numeric address: no second DNS lookup/rebinding.
                family,typ,proto,_,addr=answers[0]
                upstream=socket.socket(family,typ,proto);upstream.settimeout(8);upstream.connect(addr)
                note(host,'connected')
                self.request.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                tunnels.add(self.request,upstream)
            except Exception as exc:
                note(candidate,'denied' if isinstance(exc,ValueError) else 'transport_error')
                try:self.request.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n')
                except OSError:pass
            finally:
                if upstream:upstream.close()
    class Server(HandoffServer,socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
        request_queue_size=16
    server=Server('/ipc/egress.sock',Handler);os.chmod('/ipc/egress.sock',0o666)
    server.serve_forever()

def probe():
    assert os.getuid()!=0 and os.getuid()!=1000
    assert not os.getgroups() or set(os.getgroups())=={os.getgid()}
    for path in ('/home/jo-operator','/root/.ssh','/run/user/1000','/run/dbus/system_bus_socket','/mnt','/media','/mnt/jo-rescue-a','/mnt/jo-rescue-b','/dev/sda','/dev/dri','/sys/class','/ipc/gh.sock'):
        assert not P(path).exists(),path
    assert not any(x in os.environ for x in ('DBUS_SESSION_BUS_ADDRESS','GH_TOKEN','GITHUB_TOKEN','SSH_AUTH_SOCK'))
    import fcntl,struct
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as interface_socket:
        assert struct.unpack_from('i',fcntl.ioctl(interface_socket,0x8933,struct.pack('256s',b'lo')),16)[0]==1
    try:
        with socket.create_connection(('1.1.1.1',443),timeout=.3):pass
    except OSError:pass
    else:raise AssertionError('DIRECT_EGRESS')
    try:P('/usr/jtci-write-probe').write_text('forbidden')
    except OSError:pass
    else:raise AssertionError('USR_WRITABLE')
    P('/work/positive').write_text('42');assert P('/work/positive').read_text()=='42'
    return {'uid':os.getuid(),'gid':os.getgid(),'netns':os.readlink('/proc/self/ns/net'),'pidns':os.readlink('/proc/self/ns/pid'),'positive_write':True,'host_paths_absent':True,'direct_egress_denied':True,'usr_readonly':True}

def tar_preflight():
    import io
    actual_tar=hashlib.sha256(P('/usr/bin/tar').read_bytes()).hexdigest()
    if actual_tar!=TAR_DIGEST:raise ValueError('TAR_MOUNT_MISMATCH:'+actual_tar)
    root=P('/work/tar-preflight');root.mkdir()
    archive=root/'nested.tar.gz';dest=root/'out';dest.mkdir()
    with tarfile.open(archive,'w:gz') as t:
        item=tarfile.TarInfo('pkg/sub/sample.txt');item.mode=0o600;item.size=2
        t.addfile(item,io.BytesIO(b'42'))
    cp=subprocess.run(['/usr/bin/tar','-xzf',str(archive),'-C',str(dest)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,timeout=10)
    if cp.returncode:raise ValueError('TAR_EXTRACTION_FAILED:'+str(cp.returncode)+':'+cp.stderr[:4096])
    assert cp.returncode==0 and (dest/'pkg/sub/sample.txt').read_bytes()==b'42','TAR_COMPATIBILITY_FAILED'
    try:os.chmod(dest/'pkg/sub/sample.txt',0o4755)
    except PermissionError:pass
    else:raise ValueError('SUID_FILTER_NOT_ENFORCED')

def worker():
    os.umask(0o077)
    report=probe(); print(json.dumps(report),flush=True)
    line=sys.stdin.buffer.readline(4097)
    if len(line)>4096:raise ValueError('INPUT_LIMIT')
    request=json.loads(line)
    if request.get('mode')=='probe':return
    assert request=={'mode':'prepare'},'PREPARATION_ONLY'
    # Local loopback -> one AF_UNIX egress bridge. No host network namespace.
    tunnels=TunnelPool()
    class Bridge(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.socket(socket.AF_UNIX) as out:
                out.connect('/ipc/egress.sock');tunnels.add(self.request,out)
    class Server(HandoffServer,socketserver.TCPServer):
        allow_reuse_address=True
    server=Server(('127.0.0.1',3128),Bridge)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    # Assert proxy denies non-GitHub endpoints before handing over the token.
    with socket.create_connection(('127.0.0.1',3128),timeout=3) as s:
        s.sendall(b'CONNECT example.com:443 HTTP/1.1\r\n\r\n'); assert b'403' in s.recv(1024)
    # Positive TLS through the limited proxy, certificate/name verification enabled.
    import ssl
    with socket.create_connection(('127.0.0.1',3128),timeout=8) as s:
        s.sendall(b'CONNECT api.github.com:443 HTTP/1.1\r\n\r\n')
        header=b''
        while not header.endswith(b'\r\n\r\n'):header+=s.recv(1)
        assert b'200' in header
        with ssl.create_default_context().wrap_socket(s,server_hostname='api.github.com') as tls:
            tls.sendall(b'GET /zen HTTP/1.1\r\nHost: api.github.com\r\nUser-Agent: jtci-isolation-probe\r\nConnection: close\r\n\r\n')
            assert b'200' in tls.recv(1024).split(b'\r\n')[0]
    tar_preflight()
    dest=P('/work/runner');dest.mkdir()
    with tarfile.open('/payload/runner.tar.gz','r:gz') as archive:
        members=archive.getmembers()
        assert sum(m.size for m in members)<1500*1024*1024
        archive.extractall(dest,filter='data')
    print('READY_TO_REGISTER',flush=True)
    token_request=json.loads(sys.stdin.buffer.readline(4097))
    token=token_request.pop('token')
    assert isinstance(token,str) and 10<len(token)<1024
    token_request.clear()
    env={'PATH':'/usr/bin:/bin','HOME':'/work','LANG':'C.UTF-8','https_proxy':'http://127.0.0.1:3128','http_proxy':'http://127.0.0.1:3128','NO_PROXY':'','DOTNET_CLI_TELEMETRY_OPTOUT':'1','ACTIONS_RUNNER_HOOK_JOB_STARTED':'/payload/head-hook.sh'}
    cfg=env|{'ACTIONS_RUNNER_INPUT_TOKEN':token}
    cmd=[str(dest/'bin/Runner.Listener'),'configure','--unattended','--ephemeral','--disableupdate','--no-default-labels','--url','https://github.com/'+REPO,'--name',NAME,'--labels','self-hosted,'+LABEL,'--work','_work']
    rc=subprocess.run(cmd,cwd=dest,env=cfg,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=150).returncode
    # Registration token must not occur in logs or configuration, even in tmpfs.
    for file in dest.rglob('*'):
        if file.is_file() and file.stat().st_size<16*1024*1024:
            if token.encode() in file.read_bytes():
                file.unlink();raise ValueError('TOKEN_PERSISTENCE_REJECTED')
    cfg.clear();token=None;request.clear()
    assert rc==0,'CONFIGURATION_FAILED'
    print('CONFIGURED_EPHEMERAL_DISABLEUPDATE',flush=True)
    assert json.loads(sys.stdin.buffer.readline(4097))=={'mode':'run-approved-pr'}
    rc=subprocess.run([str(dest/'bin/Runner.Listener'),'run','--once'],cwd=dest,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=850).returncode
    print('RUNNER_EXIT='+str(rc),flush=True)
    if rc:raise ValueError('RUNNER_FAILED')

def gh(args,body=None):
    # Existing trusted host authority only; credentials never enter either service.
    def drop():os.setgroups([]);os.setgid(1000);os.setuid(1000)
    env={'PATH':'/usr/bin:/bin','HOME':'/home/jo-operator','LANG':'C.UTF-8','XDG_RUNTIME_DIR':'/run/user/1000','DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/1000/bus'}
    cp=subprocess.run(['/usr/bin/gh','api',*args]+(['--input','-'] if body is not None else []),input=json.dumps(body) if body is not None else None,text=True,capture_output=True,timeout=20,env=env,preexec_fn=drop if os.geteuid()==0 else None)
    if cp.returncode:raise RuntimeError('GITHUB_AUTHORITY_OR_API_FAILED')
    return json.loads(cp.stdout) if cp.stdout.strip() else None

def checked_file(path,limit):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>limit:raise ValueError('UNSAFE_SOURCE')
        return f.read()

def initial_report(process,evidence):
    # This boundary occurs before any token request; bounded stderr contains no credentials.
    line=process.stdout.readline(4097)
    if not line:
        try:evidence['worker_start_exit']=process.wait(timeout=5)
        except subprocess.TimeoutExpired:evidence['worker_start_exit']='EXIT_NOT_CONFIRMED'
        if evidence['worker_start_exit']!='EXIT_NOT_CONFIRMED':
            evidence['pre_registration_stderr']=process.stderr.read(4096)
        raise RuntimeError('WORKER_START_FAILED_BEFORE_REGISTRATION')
    if len(line)>4096:raise RuntimeError('WORKER_REPORT_LIMIT')
    report=json.loads(line)
    if not isinstance(report,dict):raise RuntimeError('WORKER_REPORT_INVALID')
    return report

def common(root):
    return {'DynamicUser':'yes','RootDirectory':str(root),'MountAPIVFS':'yes','InaccessiblePaths':'+/sys','PrivateDevices':'yes','PrivatePIDs':'yes','ProtectProc':'invisible','ProcSubset':'pid','ProtectHome':'yes','ProtectSystem':'strict','NoNewPrivileges':'yes','CapabilityBoundingSet':'','AmbientCapabilities':'','RestrictSUIDSGID':'yes','RestrictNamespaces':'yes','RestrictRealtime':'yes','LockPersonality':'yes','ProtectKernelTunables':'yes','ProtectKernelModules':'yes','ProtectKernelLogs':'yes','ProtectControlGroups':'yes','RemoveIPC':'yes','UMask':'0077','LimitCORE':'0','LimitNOFILE':'256','RuntimeMaxSec':'1200','TimeoutStopSec':'5','KillMode':'control-group','Restart':'no','CPUQuota':'25%','MemoryMax':'2G','MemorySwapMax':'0','TasksMax':'64','Environment':'PATH=/usr/bin:/bin HOME=/work LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1','BindReadOnlyPaths':'/usr /etc/ssl/certs /etc/ld.so.cache','TemporaryFileSystem':'/work:rw,size=1600M,mode=1777 /tmp:rw,size=32M,mode=1777','RestrictAddressFamilies':'AF_UNIX AF_INET AF_INET6','StandardOutput':'null','StandardError':'null'}

def start(role,pipe=False):
    props=common(BASE/role)
    if pipe:
        props.pop('StandardOutput');props.pop('StandardError')
    props['BindPaths']=str(BASE/'ipc')+':/ipc'
    if role=='runner':
        props.pop('BindPaths')
        props['BindReadOnlyPaths']+=' '+str(BASE/'ipc')+':/ipc '+str(BASE/'runner/payload/tar-compat')+':/usr/bin/tar /usr/local/lib/jotasks-runner/runner.tar.gz:/payload/runner.tar.gz'
        props.update(PrivateNetwork='yes',IPAddressDeny='any',IPAddressAllow='localhost',ExecPaths='+/usr/bin/tar')
    else:
        props.update(PrivateNetwork='no',MemoryMax='128M',TasksMax='24',TemporaryFileSystem='/work:rw,size=1M,mode=1777 /tmp:rw,size=1M,mode=1777')
        props['BindReadOnlyPaths']+=' /run/systemd/resolve/resolv.conf:/etc/resolv.conf'
    cmd=['/usr/bin/systemd-run','--system','--no-ask-password','--quiet','--collect','--unit='+UNIT+'-'+role,'--slice='+UNIT+'.slice']
    if pipe:cmd+=['--pipe','--wait']
    for k,v in props.items():cmd+=['--property='+k+'='+v]
    cmd+=['/usr/bin/python3','-I','/payload/installer.py','--worker' if role=='runner' else '--proxy-wait']
    return subprocess.Popen(cmd,stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,stdout=subprocess.PIPE if pipe else subprocess.DEVNULL,stderr=subprocess.PIPE if pipe else subprocess.DEVNULL,text=pipe,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})

def cleanup(remove=False):
    # Keep the independent reaper armed until BOTH local stop and remote removal succeed.
    errors=[]
    for unit in (UNIT+'-runner.service',UNIT+'-proxy.service',UNIT+'.slice'):
        try:
            subprocess.run(['/usr/bin/systemctl','stop',unit],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
            cp=subprocess.run(['/usr/bin/systemctl','is-active',unit],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
            if cp.returncode not in (3,4):errors.append('UNIT_NOT_INACTIVE')
        except Exception:errors.append('UNIT_STOP_FAILED')
    if remove and not errors:
        try:
            if BASE.exists():
                if BASE.is_symlink():raise ValueError('UNSAFE_CLEANUP_ROOT')
                shutil.rmtree(BASE)
            slice_file=P('/run/systemd/system/'+UNIT+'.slice')
            if slice_file.exists():slice_file.unlink()
            subprocess.run(['/usr/bin/systemctl','daemon-reload'],check=True,timeout=20)
            subprocess.run(['/usr/bin/systemctl','stop',UNIT+'-reap.timer'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
        except Exception:errors.append('RUNTIME_REMOVAL_FAILED')
    return errors

def deregister():
    try:
        def rows():
            suffix='?per_page=100' if BASE_REF!='main' else ''
            result=gh(['repos/'+REPO+'/actions/runners'+suffix])
            items=result['runners']
            if BASE_REF!='main' and (type(result.get('total_count')) is not int
                or result['total_count']!=len(items) or len(items)>=100):raise ValueError('RUNNER_ENUMERATION_INCOMPLETE')
            return items
        for row in rows():
            if row['name']==NAME:gh(['-X','DELETE','repos/'+REPO+'/actions/runners/'+str(row['id'])])
        return not any(r['name']==NAME for r in rows())
    except Exception:return False

def safe_egress_summary(value):
    if not isinstance(value,dict) or value.get('schema')!='jtci-egress-counts-v1':raise ValueError('AUDIT_SCHEMA')
    rows=value.get('counts')
    if not isinstance(rows,list) or len(rows)>64:raise ValueError('AUDIT_LIMIT')
    clean=[]
    for row in rows:
        if set(row)!={'host','outcome','count'} or audit_host(row['host'])!=row['host'] or row['outcome'] not in ('connected','denied','transport_error') or type(row['count']) is not int or not 1<=row['count']<=10000:raise ValueError('AUDIT_INVALID')
        clean.append(dict(row))
    return {'schema':'jtci-egress-counts-v1','counts':clean}

def resource_summary():
    out={}
    for unit in (UNIT+'.slice',UNIT+'-runner.service',UNIT+'-proxy.service'):
        try:
            group=subprocess.check_output(['/usr/bin/systemctl','show',unit,'-p','ControlGroup','--value'],text=True,timeout=5).strip()
            if not group.startswith('/') or '..' in group:continue
            root=P('/sys/fs/cgroup')/group.lstrip('/')
            out[unit]={name:(root/name).read_text()[:2048] for name in ('pids.peak','pids.events','memory.events') if (root/name).is_file()}
        except Exception:out[unit]={'state':'unavailable'}
    return out

def head_hook():
    job=json.loads(P('/payload/approved-job.json').read_text())
    expected={'GITHUB_REPOSITORY':REPO,'GITHUB_REPOSITORY_ID':str(RID),'GITHUB_EVENT_NAME':'pull_request','GITHUB_RUN_ID':str(job['run_id']),'GITHUB_RUN_ATTEMPT':'1','GITHUB_JOB':'smoke','GITHUB_WORKFLOW_REF':REPO+'/.github/workflows/smoke.yml@refs/pull/'+str(job['pr'])+'/merge'}
    assert all(os.environ.get(k)==v for k,v in expected.items()),'UNAPPROVED_JOB'
    event=json.loads(P(os.environ['GITHUB_EVENT_PATH']).read_text())
    pr=event['pull_request']
    assert event['number']==job['pr'] and pr['head']['sha']==job['head']
    assert pr['head']['repo']['id']==RID and pr['base']['ref']==BASE_REF and pr['base']['sha']==HEAD
    assert pr['head']['ref']=='feature/codex-smoke-'+job['task_id']

if __name__=='__main__':
    session=P('/payload/session.json')
    if session.exists():configure_session(json.loads(checked_file(session,4096)))
    if sys.argv[1:]==['--head-hook']:head_hook()
    elif sys.argv[1:]==['--worker']:worker()
    elif sys.argv[1:]==['--proxy-wait']:proxy(True)
    else:raise SystemExit('WORKER_MODE_REQUIRED')
