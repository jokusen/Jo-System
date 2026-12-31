"""Operator-owned fixed runtime configuration; never reads credentials."""
import json
import os
import re
import stat
from pathlib import Path
import acceptance_workflow
import codex_jobs
import codex_provider
import github_delivery


def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result: raise ValueError('DUPLICATE_ACCEPTANCE_CONFIG_KEY')
        result[key]=value
    return result


def load(config_dir, data_dir):
    path = Path(config_dir)/'software-acceptance.json'
    if not path.exists() and not path.is_symlink():
        return None, None
    parent=path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077):
        raise ValueError('UNTRUSTED_ACCEPTANCE_CONFIG')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        info=os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not 1 <= info.st_size <= 4096):
            raise ValueError('UNTRUSTED_ACCEPTANCE_CONFIG')
        data=json.loads(os.read(fd,4097),object_pairs_hook=_unique)
    finally:
        os.close(fd)
    external={'executor','grant_id','cost_policy'}
    shapes=({'schema','approved','repository','parent_sha'},
            {'schema','approved','repository','parent_sha','broker_socket'},
            {'schema','approved','repository','parent_sha','broker_socket','runner_profile','runner_id'})
    is_external=type(data) is dict and bool(set(data)&external)
    if (type(data) is not dict or (set(data)-external if is_external else set(data)) not in shapes
            or data['schema'] != 'jotasks-software-acceptance-v1'
            or data['approved'] is not True):
        raise ValueError('ACCEPTANCE_NOT_APPROVED')
    if is_external and (not external<=set(data) or data['executor']!='codex'
            or type(data['grant_id']) is not str or not re.fullmatch('[0-9a-f]{32}',data['grant_id'])
            or data['cost_policy']!='existing_chatgpt_subscription_only'):
        raise ValueError('EXTERNAL_ACCEPTANCE_NOT_APPROVED')
    cli=Path.home()/'.local/bin/codex' if is_external else Path('/unused-local-executor')
    if is_external and codex_provider.codex_native.select(cli)[1] != 'NPM_NATIVE':
        raise ValueError('EXTERNAL_NATIVE_NOT_VERIFIED')
    profile=data.get('runner_profile',acceptance_workflow.HOSTED)
    runner_id=data.get('runner_id')
    acceptance_workflow.validate(profile,data['repository'],runner_id)
    if 'runner_profile' in data and profile != acceptance_workflow.ISOLATED:
        raise ValueError('UNTRUSTED_RUNNER_PROFILE')
    root=Path(data_dir)/'software-acceptance'
    if not codex_provider._private_root(root):
        raise ValueError('UNTRUSTED_ACCEPTANCE_ROOT')
    source=root/'source'
    if source.is_symlink() or not source.is_dir():
        raise ValueError('UNTRUSTED_ACCEPTANCE_SOURCE')
    if 'broker_socket' in data:
        import github_broker
        transport=github_broker.Client(data['broker_socket'])
    else:
        transport=github_delivery.GitHubCLI('/usr/bin/gh')
    remote=github_delivery.Runtime(data['repository'],'main',data['parent_sha'],
                                  (acceptance_workflow.NAME,),transport,profile,runner_id)
    remote.validate()
    # Token-free bounded object validation before enabling the private ingress.
    if codex_jobs._snapshot(source,remote.parent_sha,profile)[4] is None:
        raise ValueError('ACCEPTANCE_WORKFLOW_MISSING')
    return codex_jobs.Runtime(cli,root,source,
                              executor='codex' if is_external else 'local_smoke_v1',runner_profile=profile,
                              grant_id=data['grant_id'] if is_external else None), remote
