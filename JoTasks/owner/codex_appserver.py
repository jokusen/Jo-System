"""Bounded Codex0.160.1 stdio client, invoked only by the existing JoTasks owner.

No database writer, HTTP ingress, free-form task, credential copy or GitHub scope.
Model output is parsed, never executed here. All receipts exclude raw diagnostics.
"""
from collections import deque
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import time

import ai_software
import codex_native

MAX_LINE = 32768
MAX_STREAM = 262144
# Official rust-v0.166.0 Linux x86_64 ELF; release archive independently verified.
RELEASE_0166_SHA256 = 'b8a11fedf24b2dfb59a70c9e52b030f9a508dcd49cd2dd0d41956f4c785156b8'
RELEASE_0166_PATH = Path('/opt/jotasks-managed/codex/releases/rust-v0.166.0/codex-x86_64-unknown-linux-musl')
# Verified against the official rust-v0.177.3 compressed release asset,
# SHA256 9d8b17587d984770c3f4f48e59b2238fede63b1475c59d9985c4c157e1f7b847.
# The managed destination is intentionally not the user's npm installation.
RELEASE_0177_SHA256 = '09896056e5ecc23fa753f5bc300cdde6bf0226f5d09aa2fe9f3e7271bfc72d5e'
RELEASE_0177_PATH = Path('/opt/jotasks-managed/codex/releases/rust-v0.177.3/codex-x86_64-unknown-linux-musl')
SUPPORTED_PROTOCOL_VERSIONS = ('0.160.1', '0.166.0', '0.177.3')


def _trusted_release_0166(path):
    return _trusted_managed_release(path, RELEASE_0166_PATH)


def _trusted_release_0177(path):
    return _trusted_managed_release(path, RELEASE_0177_PATH)


def _trusted_managed_release(path, expected):
    """Reject mutable or redirected paths; managed binary must be root-controlled."""
    if path != expected or not path.is_absolute():
        return False
    try:
        for part in (path, *path.parents):
            info = part.lstat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                return False
            if part == path:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return False
            elif not stat.S_ISDIR(info.st_mode):
                return False
    except OSError:
        return False
    return True


SAFE_METADATA = frozenset(('thread/started','thread/status/changed','account/updated',
    'account/rateLimits/updated','item/agentMessage/delta','item/reasoning/summaryTextDelta',
    'item/reasoning/summaryPartAdded','item/reasoning/textDelta'))


class ProtocolError(ValueError):
    pass


def unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ProtocolError('DUPLICATE_KEY')
        result[k]=v
    return result


def stop(proc):
    try:os.killpg(proc.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    try:proc.wait(timeout=.3)
    except subprocess.TimeoutExpired:
        try:os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        proc.wait(timeout=1)
    for stream in (proc.stdin,proc.stdout,proc.stderr):
        if stream is not None:stream.close()


class Client:
    def __init__(self,proc,timeout_seconds,*,cli_version='0.160.1',project=False):
        if cli_version not in SUPPORTED_PROTOCOL_VERSIONS:
            raise ValueError('UNSUPPORTED_CODEX_VERSION')
        self.cli_version=cli_version
        self.project=project
        if project and cli_version!='0.177.3':raise ValueError('UNSUPPORTED_CODEX_VERSION')
        # Protocol byte/framing bounds, not a model quota or credit limit.
        self.line_limit=512*1024 if project else MAX_LINE
        self.stream_limit=2*1024*1024 if project else MAX_STREAM
        self.event_limit=8192 if project else 1024
        self.answer_limit=65536 if project else 8192
        self.proc=proc;self.deadline=time.monotonic()+timeout_seconds
        self.selector=selectors.DefaultSelector();self.buffer=bytearray()
        self.total=0;self.events=0;self.serial=0;self.queue=deque()
        self.started_seen=False;self.thread=None;self.turn=None;self.completed=None;self.text=None;self.usage=None
        self.cancel=None;self.interrupt_id=None;self.interrupt_confirmed=False
        self.progress=lambda stage:None
        for stream in (proc.stdout,proc.stderr):
            os.set_blocking(stream.fileno(),False)
            self.selector.register(stream,selectors.EVENT_READ)

    def send(self,method,params=None,*,notification=False):
        message={'method':method}
        if params is not None:message['params']=params
        if not notification:
            self.serial+=1;message['id']=self.serial
        try:
            self.proc.stdin.write((json.dumps(message,separators=(',',':'))+'\n').encode())
            self.proc.stdin.flush()
        except (BrokenPipeError,OSError):raise ProtocolError('PIPE_CLOSED') from None
        return message.get('id')

    def _interrupt(self):
        if self.thread and self.turn and self.interrupt_id is None:
            self.interrupt_id=self.send('turn/interrupt',{'threadId':self.thread,'turnId':self.turn})

    def next(self):
        while True:
            if self.cancel is not None and self.cancel.is_set():self._interrupt()
            if time.monotonic()>=self.deadline:raise TimeoutError()
            if b'\n' in self.buffer:
                line,_,rest=self.buffer.partition(b'\n');self.buffer=bytearray(rest)
                if not line or len(line)>self.line_limit:raise ProtocolError('LINE_LIMIT')
                self.events+=1
                if self.events>self.event_limit:raise ProtocolError('EVENT_LIMIT')
                try:value=json.loads(line,object_pairs_hook=unique)
                except (ValueError,UnicodeError):raise ProtocolError('INVALID_JSON') from None
                if type(value) is not dict:raise ProtocolError('INVALID_ENVELOPE')
                if 'method' in value:
                    if 'id' in value:raise ProtocolError('UNSOLICITED_SERVER_REQUEST')
                    if type(value['method']) is not str or type(value.get('params')) is not dict:
                        raise ProtocolError('INVALID_NOTIFICATION')
                elif type(value.get('id')) is not int or ('result' in value)==('error' in value):
                    raise ProtocolError('INVALID_RESPONSE')
                return value
            if len(self.buffer)>self.line_limit:raise ProtocolError('LINE_LIMIT')
            if not self.selector.get_map():raise ProtocolError('EOF_BEFORE_COMPLETION')
            for key,_ in self.selector.select(.05):
                try:data=os.read(key.fileobj.fileno(),4096)
                except BlockingIOError:continue
                if not data:
                    self.selector.unregister(key.fileobj);continue
                self.total+=len(data)
                if self.total>self.stream_limit:raise ProtocolError('STREAM_LIMIT')
                if key.fileobj is self.proc.stdout:self.buffer.extend(data)

    def rpc(self,method,params):
        request_id=self.send(method,params)
        while True:
            event=self.next()
            if 'method' in event:
                # Handle turn/started immediately: cancellation can race the reply.
                if self.thread:self.notification(event)
                else:self.queue.append(event)
                continue
            if event['id']==self.interrupt_id:
                if 'error' in event:raise ProtocolError('INTERRUPT_REJECTED')
                continue
            if event['id']!=request_id:raise ProtocolError('RESPONSE_ID_MISMATCH')
            if 'error' in event:raise ProtocolError('RPC_REJECTED')
            return event['result']

    def initialize(self):
        data=self.rpc('initialize',{'clientInfo':{'name':'jotasks','version':'1'},
                                  'capabilities':{'experimentalApi':False}})
        if type(data) is not dict or not re.match(
                r'^[^/]+/'+re.escape(self.cli_version)+r'(?:\s|$)',str(data.get('userAgent',''))):
            raise ProtocolError('SERVER_VERSION_MISMATCH')
        self.send('initialized',notification=True)
        data=self.rpc('account/read',{'refreshToken':False})
        if type(data) is not dict or type(data.get('account')) is not dict:
            raise ProtocolError('AUTH_REQUIRED')
        if data['account'].get('type')!='chatgpt':raise ProtocolError('SUBSCRIPTION_AUTH_REQUIRED')
        return {'version':self.cli_version,'initialized':True,'authenticated':True,'auth_type':'chatgpt'}

    def inspect(self):
        try:return self.initialize()
        finally:self.selector.close();stop(self.proc)

    def project_metadata(self,event,*,startup=False):
        if not self.project:return False
        method=event['method'];params=event['params']
        if method=='configWarning':
            # Exact warning from the pinned 0.177.3 binary on this host:
            # inner bubblewrap user namespaces are unavailable. Only the
            # tool-free project worker has an independently proved outer
            # filesystem/network/process boundary. No other warning admitted.
            raw=json.dumps(params,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()
            if not startup or hashlib.sha256(raw).hexdigest()!='04297a1cb8a1bb7ea08e909d8becdb472763ba6aac4afbb35db5659e91759e9c':
                raise ProtocolError('UNSAFE_PROJECT_CONFIG_WARNING')
            return True
        if method=='warning':
            # This exact notice confirms the intentionally disabled code-mode host.
            if (set(params)!={'message','threadId'} or params['threadId']!=self.thread
                    or params['message'] not in (
                    'Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed; enable `features.code_mode_host` and install `codex-code-mode-host`.',
                    'Code Mode is unavailable because code-mode host is disabled. Code mode will fail closed: enable `features.code_mode_host` and install `codex-code-mode-host`.')):
                raise ProtocolError('UNSAFE_PROJECT_WARNING')
            return True
        if method=='remoteControl/status/changed':
            if set(params)!={'environmentId','installationId','serverName','status'} or params['status']!='disabled':
                raise ProtocolError('REMOTE_CONTROL_NOT_DISABLED')
            return True
        return False

    def text_item(self,item):
        if type(item) is not dict:return False
        if item.get('type') in ('agentMessage','reasoning'):return True
        if not self.project or item.get('type')!='userMessage':return False
        content=item.get('content')
        return (type(content) is list and len(content)==1 and type(content[0]) is dict
                and set(content[0])<={'type','text','text_elements','textElements'}
                and content[0].get('type')=='text' and content[0].get('text')==self.project_prompt
                and not content[0].get('text_elements') and not content[0].get('textElements'))

    def notification(self,event):
        method=event['method'];p=event['params']
        if self.project_metadata(event):return
        if method in SAFE_METADATA:
            if 'threadId' in p and p['threadId']!=self.thread:raise ProtocolError('THREAD_ID_MISMATCH')
            if 'turnId' in p and p['turnId']!=self.turn:raise ProtocolError('TURN_ID_MISMATCH')
            return
        if p.get('threadId')!=self.thread:raise ProtocolError('THREAD_ID_MISMATCH')
        if method in ('turn/started','turn/completed'):
            turn=p.get('turn',{})
            if type(turn) is not dict or type(turn.get('id')) is not str:
                raise ProtocolError('INVALID_TURN')
            if self.turn is not None and turn['id']!=self.turn:raise ProtocolError('TURN_ID_MISMATCH')
            if method=='turn/started':
                if self.started_seen:raise ProtocolError('DUPLICATE_START')
                self.started_seen=True;self.turn=turn['id'];self.progress('RUNNING')
                return
            if self.completed is not None:raise ProtocolError('DUPLICATE_COMPLETION')
            items=turn.get('items',[])
            if type(items) is not list or any(not self.text_item(item) for item in items):
                raise ProtocolError('TOOL_ITEM_FORBIDDEN')
            self.completed=turn.get('status')
            if self.completed=='interrupted':self.interrupt_confirmed=True
            if self.completed not in ('completed','interrupted','failed'):raise ProtocolError('INVALID_TURN_STATUS')
            return
        if p.get('turnId')!=self.turn:raise ProtocolError('TURN_ID_MISMATCH')
        if method in ('item/started','item/completed'):
            item=p.get('item',{})
            if not self.text_item(item):
                raise ProtocolError('TOOL_ITEM_FORBIDDEN')
            if method=='item/completed' and item['type']=='agentMessage':
                if self.text is not None or type(item.get('text')) is not str:
                    raise ProtocolError('INVALID_MESSAGE_SEQUENCE')
                if len(item['text'].encode())>self.answer_limit:raise ProtocolError('ANSWER_LIMIT')
                self.text=item['text']
            return
        if method=='thread/tokenUsage/updated':
            try:u=p['tokenUsage']['total']
            except (KeyError,TypeError):raise ProtocolError('INVALID_USAGE') from None
            keys=('inputTokens','cachedInputTokens','outputTokens','reasoningOutputTokens','totalTokens')
            if (type(u) is not dict or any(type(u.get(k)) is not int or u[k]<0 for k in keys)
                    or u['cachedInputTokens']>u['inputTokens'] or u['reasoningOutputTokens']>u['outputTokens']
                    or u['totalTokens']!=u['inputTokens']+u['outputTokens']):raise ProtocolError('INVALID_USAGE')
            if not self.project and u['outputTokens']>768:raise ProtocolError('TOKEN_ACCEPTANCE_LIMIT')
            self.usage={'input_tokens':u['inputTokens'],'cached_input_tokens':u['cachedInputTokens'],
                        'output_tokens':u['outputTokens'],'reasoning_output_tokens':u['reasoningOutputTokens']}
            return
        raise ProtocolError('UNSUPPORTED_NOTIFICATION')

    def run(self,bound_request,model,cwd,*,cancel=None,progress=None,before_turn=None):
        if self.project:raise ValueError('APPSERVER_LEGACY_PROFILE_REQUIRED')
        return self._run_text(lambda:ai_software.prompt(bound_request),
            lambda:bound_output_schema(bound_request),
            lambda text:ai_software.candidate(text,bound_request),model,cwd,
            cancel=cancel,progress=progress,before_turn=before_turn)

    def run_project(self,request,cwd):
        # Only the existing immutable systemd worker may use this public-source
        # protocol. It independently reconstructs the signed request and proves
        # the outer isolation before launching this client. Legacy smoke
        # admission and hard-budget rules are unchanged.
        if not self.project or request.get('provider')!='codex':
            raise ValueError('APPSERVER_PROJECT_PROFILE_REQUIRED')
        return self._run_text(lambda:request['prompt'],
            lambda:project_output_schema(request['index']),
            lambda text:json.loads(text,object_pairs_hook=unique),None,cwd)

    def _run_text(self,prompt_fn,schema_fn,decode,model,cwd,*,cancel=None,progress=None,before_turn=None):
        self.cancel=cancel;self.progress=progress or self.progress
        try:
            prompt=prompt_fn()
            if self.project:self.project_prompt=prompt
            if cancel is not None and cancel.is_set():return {'status':'CANCELLED','reason':'PRE_CANCELLED'}
            self.initialize();self.progress('STARTING')
            params={'modelProvider':'openai','cwd':str(cwd),
                'approvalPolicy':'never','sandbox':'read-only','ephemeral':True}
            if model is not None:params['model']=model
            started=self.rpc('thread/start',params)
            if (type(started) is not dict or
                (started.get('model')!=model if model is not None else
                 not isinstance(started.get('model'),str) or not started['model']) or
                started.get('modelProvider')!='openai' or started.get('approvalPolicy')!='never'
                or started.get('sandbox')!={'type':'readOnly','networkAccess':False}):
                raise ProtocolError('EFFECTIVE_POLICY_MISMATCH')
            self.thread=started['thread']['id']
            if type(self.thread) is not str or not self.thread:raise ProtocolError('INVALID_THREAD_ID')
            for event in self.queue:
                if self.project_metadata(event,startup=True):continue
                if event['method'] not in ('account/updated','account/rateLimits/updated','thread/started','thread/status/changed'):
                    raise ProtocolError('UNSAFE_OR_UNSUPPORTED_STARTUP_NOTIFICATION')
            self.queue.clear()
            if cancel is not None and cancel.is_set():
                return {'status':'CANCELLED','reason':'CANCEL_BEFORE_TURN','interrupt_confirmed':False}
            if before_turn is not None:
                try:before_turn()
                except ProtocolError:raise
                except (ValueError,TypeError):raise ProtocolError('AUTH_EXPIRED_OR_CHANGED_BEFORE_TURN') from None
            if cancel is not None and cancel.is_set():
                return {'status':'CANCELLED','reason':'CANCEL_BEFORE_TURN','interrupt_confirmed':False}
            started=self.rpc('turn/start',{'threadId':self.thread,'input':[{'type':'text','text':prompt}],
                'approvalPolicy':'never','sandboxPolicy':{'type':'readOnly','networkAccess':False},
                'outputSchema':schema_fn()})
            turn=started.get('turn',{}).get('id')
            if not turn or self.turn is not None and turn!=self.turn:raise ProtocolError('TURN_ID_MISMATCH')
            if self.turn is None:self.turn=turn;self.progress('RUNNING')
            while self.completed is None or self.completed=='completed' and self.usage is None:
                event=self.next()
                if 'method' in event:self.notification(event)
                elif event['id']!=self.interrupt_id or 'error' in event:raise ProtocolError('UNEXPECTED_RESPONSE')
            if cancel is not None and cancel.is_set() or self.completed=='interrupted':
                return {'status':'CANCELLED','reason':'CANCELLED','interrupt_confirmed':self.interrupt_confirmed}
            if self.completed!='completed':raise ProtocolError('PROVIDER_TURN_FAILED')
            if self.text is None:raise ProtocolError('MISSING_MESSAGE')
            candidate=decode(self.text)
            return {'status':'SUCCEEDED','reason':'PROTOCOL_COMPLETE','candidate':candidate,
                    'usage':self.usage,'interrupt_confirmed':False}
        except TimeoutError:
            try:self._interrupt()
            except (ValueError,OSError):pass
            return {'status':'CANCELLED' if cancel is not None and cancel.is_set() else 'TIMED_OUT',
                    'reason':'DEADLINE_EXCEEDED','interrupt_confirmed':False}
        except (ValueError,TypeError,KeyError,OSError) as e:
            return {'status':'FAILED','reason':str(e) if type(e) is ProtocolError else 'INVALID_PROVIDER_RESPONSE'}
        finally:self.selector.close();stop(self.proc)



def project_output_schema(index):
    if type(index) is not int or index not in (0,1,2,3,4):
        raise ValueError('APPSERVER_PROJECT_INDEX')
    field=('paths','edits','tasks','tasks','edits')[index]
    keys=('function','test_file','objective') if index==2 else ('path','old','new')
    if index==3:
        item={'type':'object','properties':{
            'paths':{'type':'array','items':{'type':'string'}},
            'objective':{'type':'string'}},
            'required':['paths','objective'],'additionalProperties':False}
    else:
        item={'type':'string'} if index==0 else {
            'type':'object','properties':{k:{'type':'string'} for k in keys},
            'required':list(keys),'additionalProperties':False}
    return {'type':'object','properties':{
        'status':{'type':'string','enum':['ready','unsupported']},
        field:{'type':'array','items':item},'reason':{'type':'string'}},
        'required':['status',field,'reason'],'additionalProperties':False}


def bound_output_schema(bound_request):
    """Turn-scoped upstream structure constraint, never a permission or token cap.

    These exact enum fields are derived from our immutable software contract.
    ai_software.candidate still verifies original bytes, scope and source AST;
    structured output cannot attest functional correctness or zero billing.
    """
    ai_software.prompt(bound_request)
    required = ('task_id', 'parent_sha', 'spec_sha256', 'path', 'content')
    properties = {
        key: {'type': 'string', 'enum': [bound_request[key]]}
        for key in required[:3]
    }
    properties['path'] = {'type': 'string', 'enum': [ai_software.PATH]}
    properties['content'] = {'type': 'string'}
    return {'type': 'object', 'properties': properties,
            'required': list(required), 'additionalProperties': False}



@dataclass(frozen=True)
class Runtime:
    cli_path: Path
    scratch_root: Path
    parent_sha: str
    grant_id: str
    model: str
    native_sha256: str
    approved_at: int
    expires_at: int
    token_limit_policy: str
    timeout_seconds: int = 120
    cost_policy: str = 'existing_chatgpt_subscription_only'
    cli_version: str = '0.160.1'

    def validate(self,task=None,*,now=None):
        now=int(time.time()) if now is None else now
        if (not re.fullmatch('[0-9a-f]{40}',self.parent_sha)
            or not re.fullmatch('[0-9a-f]{32}',self.grant_id)
            or not re.fullmatch('[0-9a-f]{64}',self.native_sha256)
            or not re.fullmatch('[a-zA-Z0-9_.-]{1,80}',self.model)
            or type(self.approved_at) is not int or type(self.expires_at) is not int
            or not self.approved_at<=now<self.expires_at<=self.approved_at+600
            or type(self.timeout_seconds) is not int or not 1<=self.timeout_seconds<=120
            or self.cost_policy!='existing_chatgpt_subscription_only'
            or self.token_limit_policy!='operator_acknowledged_acceptance_only'
            or self.cli_version not in SUPPORTED_PROTOCOL_VERSIONS
            or (self.cli_version=='0.166.0' and (self.native_sha256!=RELEASE_0166_SHA256
                or self.cli_path!=RELEASE_0166_PATH))
            or (self.cli_version=='0.177.3' and (self.native_sha256!=RELEASE_0177_SHA256
                or self.cli_path!=RELEASE_0177_PATH))):
            raise ValueError('APPSERVER_GRANT_NOT_VALID')
        if task is not None and (task.kind!=ai_software.KIND or task.parent_sha!=self.parent_sha
                or task.external_grant_id!=self.grant_id or task.max_cost_cents!=0
                or task.timeout_seconds!=self.timeout_seconds):
            raise ValueError('APPSERVER_TASK_NOT_AUTHORIZED')
        return self


def load(config_dir,data_dir):
    """Read an operator-supplied NEW grant. This code never issues approvals."""
    path=Path(config_dir)/'codex-appserver.json'
    if not path.exists():return None
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o600
                or st.st_nlink!=1 or not 1<=st.st_size<=4096):raise ValueError('UNTRUSTED_APPSERVER_GRANT')
        data=json.loads(os.read(fd,4097),object_pairs_hook=unique)
    finally:os.close(fd)
    if (type(data) is not dict or data.pop('schema',None)!='jotasks-codex-appserver-grant-v1'
            or data.pop('approved',None) is not True or data.pop('allowed_task',None)!=ai_software.KIND
            or type(data.get('model_calls')) is not int or data.pop('model_calls',None)!=1
            or type(data.get('max_cost_cents')) is not int or data.pop('max_cost_cents',None)!=0):
        raise ValueError('APPSERVER_GRANT_NOT_VALID')
    cli_version=data.get('cli_version','0.160.1')
    if cli_version not in SUPPORTED_PROTOCOL_VERSIONS:
        raise ValueError('APPSERVER_GRANT_NOT_VALID')
    cli_path=(Path.home()/'.local/bin/codex' if cli_version=='0.160.1'
              else RELEASE_0177_PATH if cli_version=='0.177.3' else RELEASE_0166_PATH)
    return Runtime(cli_path=cli_path,
        scratch_root=Path(data_dir)/'codex-appserver',**data).validate()


def _outer_sandbox_argv(native,auth,*,network,timeout_seconds):
    """Shared outer filesystem layout; not itself a host security attestation."""
    argv=['/usr/bin/timeout','--kill-after=1',str(timeout_seconds),'/usr/bin/prlimit',
        '--as=2147483648','--cpu=60','--fsize=67108864','--nofile=64','--','/usr/bin/bwrap',
        '--die-with-parent','--new-session','--unshare-pid','--unshare-ipc','--unshare-uts',
        '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin',
        '--symlink','usr/sbin','/sbin','--ro-bind','/lib','/lib','--ro-bind','/lib64','/lib64',
        '--proc','/proc','--dev','/dev','--size','67108864','--tmpfs','/tmp',
        '--size','67108864','--tmpfs',str(Path.home()/'.codex'),
        '--ro-bind',str(auth),str(auth),'--ro-bind',str(native),'/codex',
        '--ro-bind','/etc/ssl','/etc/ssl','--ro-bind','/etc/resolv.conf','/etc/resolv.conf',
        '--ro-bind','/etc/hosts','/etc/hosts','--chdir','/tmp']
    if not network:argv+=['--unshare-net']
    return argv


def launch(cli_path,scratch_root,*,network=False,expected_sha256=None,timeout_seconds=120,
           check_sandbox=False,cli_version='0.160.1'):
    """Private filesystem/configuration, stdio only; reuse auth by read-only bind."""
    import codex_provider
    if not codex_provider._private_root(scratch_root):raise ValueError('UNTRUSTED_SCRATCH_ROOT')
    if cli_version=='0.166.0' and not _trusted_release_0166(Path(cli_path)):
        raise ValueError('OFFICIAL_RELEASE_0166_NOT_VERIFIED')
    if cli_version=='0.177.3' and not _trusted_release_0177(Path(cli_path)):
        raise ValueError('OFFICIAL_RELEASE_0177_NOT_VERIFIED')
    native,kind=codex_native.select(cli_path)
    if cli_version=='0.160.1':
        if kind!='NPM_NATIVE':raise ValueError('EXACT_NATIVE_REQUIRED')
    elif cli_version=='0.166.0':
        if (kind!='NATIVE_ELF' or Path(cli_path).is_symlink()
                or native.name!='codex-x86_64-unknown-linux-musl'
                or expected_sha256!=RELEASE_0166_SHA256):
            raise ValueError('OFFICIAL_RELEASE_0166_NOT_VERIFIED')
    elif cli_version=='0.177.3':
        if (kind!='NATIVE_ELF' or Path(cli_path).is_symlink()
                or native.name!='codex-x86_64-unknown-linux-musl'
                or expected_sha256!=RELEASE_0177_SHA256):
            raise ValueError('OFFICIAL_RELEASE_0177_NOT_VERIFIED')
    else:
        raise ValueError('UNSUPPORTED_CODEX_VERSION')
    if expected_sha256 is not None:
        with native.open('rb') as binary:
            actual_sha=hashlib.file_digest(binary,'sha256').hexdigest()
        if actual_sha!=expected_sha256:
            raise ValueError('NATIVE_HASH_CHANGED')
    auth=Path.home()/'.codex/auth.json'
    if (auth.is_symlink() or not auth.is_file() or auth.stat().st_mode & 0o077
            or auth.stat().st_uid!=os.getuid() or auth.stat().st_nlink!=1):
        raise ValueError('AUTH_FILE_NOT_PRIVATE')
    # No inherited user/project config, plugins, hooks, MCP servers or host files.
    outer=_outer_sandbox_argv(native,auth,network=network,timeout_seconds=timeout_seconds)
    argv=outer.copy()
    argv+=['/codex','app-server','--listen','stdio://','-c','forced_login_method="chatgpt"',
        '-c','model_provider="openai"','-c','web_search="disabled"','-c','notify=[]',
        '-c','mcp_servers={}','-c','analytics.enabled=false']
    for feature in ('shell_tool','unified_exec','apply_patch_freeform','js_repl','apps','plugins',
                    'hooks','codex_hooks','plugin_hooks','multi_agent','browser_use','computer_use',
                    'view_image','image_generation','search_tool','code_mode'):
        argv+=['-c','features.'+feature+'=false']
    if check_sandbox:
        argv=outer+['/usr/bin/bwrap','--unshare-user','--ro-bind','/','/',
                    '--unshare-net','--','/usr/bin/true']
    env={k:v for k,v in os.environ.items() if k in ('HOME','LANG','LC_ALL','USER','LOGNAME')}
    env['PATH']='/usr/bin:/bin'
    return subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            cwd=scratch_root,env=env,start_new_session=True,close_fds=True)


def sandbox_available(runtime):
    """Model-free nested startup probe in provider network mode, not an effective-policy attestation.

    Startup warnings are asynchronous and cannot substitute for this gate.
    Never change kernel settings or weaken the requested read-only policy.
    """
    proc=None
    try:
        proc=launch(runtime.cli_path,runtime.scratch_root,network=True,
            expected_sha256=runtime.native_sha256,timeout_seconds=4,check_sandbox=True,
            cli_version=runtime.cli_version)
        out,err=proc.communicate(timeout=5)
        return proc.returncode==0 and not out and not err
    except (ValueError,OSError,subprocess.TimeoutExpired):
        return False
    finally:
        if proc is not None:stop(proc)



def hard_generation_budget_available(runtime):
    """No verified provider-enforced token/cost cap for supported Codex versions.

    The versioned turn/start schema has no hard output-token parameter. A
    post-hoc usage check, process timeout or operator acknowledgement cannot
    prove a pre-turn budget. This deliberately remains false until a separately
    reviewed backend verifies enforcement before any model request.
    """
    return False


def authorize_turn(runtime,task):
    runtime.validate(task)
    if not sandbox_available(runtime):raise ProtocolError('SANDBOX_CAPABILITY_UNAVAILABLE')
    runtime.validate(task)  # even the non-model capability check can outlive a grant


def inspect(cli_path,scratch_root,*,cli_version='0.160.1',expected_sha256=None):
    return Client(launch(cli_path,scratch_root,network=False,timeout_seconds=15,
        cli_version=cli_version,expected_sha256=expected_sha256),15,cli_version=cli_version).inspect()


def execute(task,runtime,*,cancel=None,progress=None):
    if type(runtime) is not Runtime:
        return {'status':'BLOCKED','reason':'APPSERVER_FRESH_GRANT_REQUIRED'}
    try:
        runtime.validate(task)
        # Before launch/auth refresh: no attempt may spend an unbounded turn.
        if not hard_generation_budget_available(runtime):
            return {'status':'BLOCKED','reason':'APPSERVER_HARD_BUDGET_UNAVAILABLE'}
        bound=ai_software.request(task.request_id,task.parent_sha)
        proc=launch(runtime.cli_path,runtime.scratch_root,network=True,
                    expected_sha256=runtime.native_sha256,timeout_seconds=runtime.timeout_seconds,
                    cli_version=runtime.cli_version)
        return Client(proc,runtime.timeout_seconds,cli_version=runtime.cli_version).run(bound,runtime.model,'/tmp',cancel=cancel,progress=progress,
            before_turn=lambda:authorize_turn(runtime,task))
    except (ValueError,OSError,TypeError):
        return {'status':'BLOCKED','reason':'APPSERVER_PREFLIGHT_FAILED'}
