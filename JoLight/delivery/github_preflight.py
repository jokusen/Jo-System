"""Read-only GitHub remote/PR/CI evidence collection; NEVER an authorization.

Only GET endpoints are used. Reviews and exact diff/scope validation are NOT
complete here, so results must never drive a merge, job dispatch or deployment.
Use a trusted GitHub API transport; fixtures and caller data prove nothing.
"""
from __future__ import annotations

import json
import math
import re
from urllib.parse import quote
from urllib.request import Request, HTTPRedirectHandler, build_opener

REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
BRANCH_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$')
SHA_RE = re.compile(r'^[a-f0-9]{40}$')
WORKFLOW_RE = re.compile(r'^\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml$')
_API_ROUTE = re.compile(
    r'/repos/[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*'
    r'(?:/git/ref/heads/[A-Za-z0-9][A-Za-z0-9._/-]*'
    r'|/pulls/[1-9][0-9]*'
    r'|/actions/runs\?head_sha=[a-f0-9]{40}&per_page=100&page=[1-9][0-9]*'
    r'|/actions/runs/[1-9][0-9]*/jobs\?per_page=100&page=[1-9][0-9]*)?'
)


class EvidenceError(ValueError):
    """A safe error code; never include raw API responses or secrets."""


def _sha(v):
    return type(v) is str and SHA_RE.fullmatch(v) is not None


def _object(parent, key):
    value = parent.get(key)
    if type(value) is not dict:
        raise EvidenceError('GITHUB_UNEXPECTED_RESPONSE')
    return value


def _get(get_json, route):
    try:
        value = get_json(route)
    except EvidenceError:
        raise
    except Exception as exc:
        raise EvidenceError('GITHUB_READ_FAILED') from exc
    if type(value) is not dict:
        raise EvidenceError('GITHUB_UNEXPECTED_RESPONSE')
    return value


def _paged(get_json, root, key):
    """Require complete, consistent pagination; never trust a truncated page."""
    all_items=[]
    total=None
    for page in range(1,12):
        data=_get(get_json, root + ('&' if '?' in root else '?') + 'per_page=100&page=' + str(page))
        if (type(data.get('total_count')) is not int or data['total_count'] < 0
                or type(data.get(key)) is not list):
            raise EvidenceError('GITHUB_PAGINATION_INVALID')
        if total is None:
            total=data['total_count']
            if (total>=1000 and key=='workflow_runs') or total>1000:
                raise EvidenceError('GITHUB_PAGE_BUDGET_EXCEEDED')
        elif data['total_count']!=total:
            raise EvidenceError('GITHUB_PAGINATION_CHANGED')
        items=data[key]
        if not all(type(item) is dict for item in items):
            raise EvidenceError('GITHUB_PAGINATION_INVALID')
        all_items.extend(items)
        if len(all_items)>total:
            raise EvidenceError('GITHUB_PAGINATION_INVALID')
        if len(all_items)==total:
            ids=[v.get('id') for v in all_items]
            if any(type(i) is not int or i<1 for i in ids) or len(ids)!=len(set(ids)):
                raise EvidenceError('GITHUB_DUPLICATE_RECORD')
            return all_items
        if len(items)!=100:
            raise EvidenceError('GITHUB_INCOMPLETE_PAGE')
    raise EvidenceError('GITHUB_PAGE_BUDGET_EXCEEDED')


def collect_readonly(get_json, repo, branch, *, expected_workflow=None, required_jobs=None,
                     pr_number=None, expected_parent=None, expected_base=None):
    """Inspect remote SHA, PR association, exact-SHA expected workflow jobs.

    get_json(path) must be a previously authorized, authenticated, GET-only
    transport. No property returned here authorizes any external action.
    Review threads, artifact bytes, commit changed-files and executor status
    remain unverified by design.
    """
    if (type(expected_workflow) is not str or WORKFLOW_RE.fullmatch(expected_workflow) is None
            or '..' in expected_workflow):
        raise EvidenceError('INVALID_EXPECTED_WORKFLOW')
    if (type(required_jobs) not in (tuple,list) or not required_jobs
            or any(type(name) is not str or not name.strip() or len(name)>200 for name in required_jobs)
            or len(required_jobs)!=len(set(required_jobs))):
        raise EvidenceError('INVALID_REQUIRED_JOBS')
    if type(repo) is not str or REPO_RE.fullmatch(repo) is None or '..' in repo or any(part in ('.','..') for part in repo.split('/')):
        raise EvidenceError('INVALID_REPOSITORY')
    if (type(branch) is not str or BRANCH_RE.fullmatch(branch) is None
            or '..' in branch or '//' in branch or '@{' in branch
            or branch.endswith(('/', '.')) or any(x.startswith('.') or x.endswith('.lock') for x in branch.split('/'))):
        raise EvidenceError('INVALID_BRANCH')
    if pr_number is not None and (type(pr_number) is not int or pr_number < 1):
        raise EvidenceError('INVALID_PULL_REQUEST')
    if pr_number is not None:
        if (type(expected_base) is not str or BRANCH_RE.fullmatch(expected_base) is None
                or '..' in expected_base or '//' in expected_base or '@{' in expected_base
                or expected_base.endswith(('/', '.'))
                or any(x.startswith('.') or x.endswith('.lock') for x in expected_base.split('/'))):
            raise EvidenceError('INVALID_OR_MISSING_EXPECTED_BASE_BRANCH')
    elif expected_base is not None:
        raise EvidenceError('EXPECTED_BASE_REQUIRES_PULL_REQUEST')
    if expected_parent is not None and not _sha(expected_parent):
        raise EvidenceError('INVALID_PARENT_SHA')
    base='/repos/'+repo
    repository=_get(get_json, base)
    if repository.get('full_name')!=repo:
        raise EvidenceError('GITHUB_REPOSITORY_MISMATCH')
    refpath=base+'/git/ref/heads/'+quote(branch,safe='/')
    ref=_get(get_json,refpath)
    if ref.get('ref')!='refs/heads/'+branch or _object(ref, 'object').get('type')!='commit':
        raise EvidenceError('GITHUB_BRANCH_MISMATCH')
    sha=ref['object'].get('sha')
    if not _sha(sha):
        raise EvidenceError('GITHUB_SHA_INVALID')

    if pr_number is not None:
        pr=_get(get_json,base+'/pulls/'+str(pr_number))
        head=_object(pr, 'head')
        target=_object(pr, 'base')
        if (pr.get('number')!=pr_number or pr.get('state')!='open'
                or pr.get('merged_at') is not None or head.get('sha')!=sha
                or head.get('ref')!=branch or _object(head, 'repo').get('full_name')!=repo
                or _object(target, 'repo').get('full_name')!=repo
                or target.get('ref')!=expected_base
                or not _sha(target.get('sha'))):
            raise EvidenceError('GITHUB_PR_HEAD_OR_IDENTITY_MISMATCH')
    runs=_paged(get_json,base+'/actions/runs?head_sha='+sha,'workflow_runs')
    ci='WAITING_FOR_EXACT_HEAD_CI'
    # One expected workflow run must contain the complete matrix. Never combine
    # unrelated workflows, older runs or jobs belonging to another head/run.
    def matching_runs(records):
        return [r for r in records if r.get('path')==expected_workflow
                and r.get('head_sha')==sha and r.get('head_branch')==branch
                and _object(r, 'head_repository').get('full_name')==repo
                and r.get('event') in ('push','pull_request')]
    exact=matching_runs(runs)
    run=None
    if exact:
        run=max(exact, key=lambda r:r['id'])
        if type(run.get('run_attempt')) is not int or run['run_attempt'] < 1:
            raise EvidenceError('GITHUB_RUN_ATTEMPT_INVALID')
        seen=set()
        successful=set()
        failures=False
        if run.get('conclusion')=='failure':
            ci='CI_FAILED'
        elif run.get('status')=='completed' and run.get('conclusion')=='success':
            jobs=_paged(get_json,base+'/actions/runs/'+str(run['id'])+'/jobs','jobs')
            for job in jobs:
                if (job.get('head_sha')!=sha or job.get('run_id')!=run['id']
                        or job.get('head_branch')!=branch
                        or type(job.get('run_attempt')) is not int
                        or job.get('run_attempt')!=run['run_attempt']):
                    raise EvidenceError('GITHUB_JOB_IDENTITY_MISMATCH')
                name=job.get('name','')
                if name not in required_jobs:
                    continue
                if name in seen:
                    raise EvidenceError('GITHUB_DUPLICATE_REQUIRED_JOB')
                seen.add(name)
                if job.get('status')=='completed' and job.get('conclusion')=='success':
                    successful.add(name)
                if job.get('conclusion')=='failure':
                    failures=True
            if failures:
                ci='CI_FAILED'
            elif successful==set(required_jobs):
                ci='SUCCESS_ON_EXACT_HEAD'
    if run is not None:
        latest=matching_runs(_paged(get_json,base+'/actions/runs?head_sha='+sha,'workflow_runs'))
        fields=('id','run_attempt','status','conclusion')
        current=max(latest,key=lambda r:r['id']) if latest else {}
        if any(current.get(key)!=run.get(key) for key in fields):
            raise EvidenceError('GITHUB_RUN_CHANGED_DURING_READ')
    # Detect head changes during collection instead of issuing stale evidence.
    final=_get(get_json,refpath)
    if (final.get('ref')!='refs/heads/'+branch
            or _object(final, 'object').get('type')!='commit'
            or _object(final, 'object').get('sha')!=sha):
        raise EvidenceError('GITHUB_HEAD_CHANGED_DURING_READ')

    if pr_number is not None:
        final_pr=_get(get_json,base+'/pulls/'+str(pr_number))
        # Compare association and target, not changing comment counts or prose.
        if (final_pr.get('number')!=pr_number or final_pr.get('state')!='open'
                or final_pr.get('merged_at') is not None
                or _object(final_pr, 'head').get('sha')!=sha
                or final_pr['head'].get('ref')!=branch
                or _object(final_pr['head'],'repo').get('full_name')!=repo
                or _object(final_pr,'base').get('ref')!=expected_base
                or final_pr['base'].get('sha')!=target.get('sha')
                or _object(final_pr['base'],'repo').get('full_name')!=repo):
            raise EvidenceError('GITHUB_PR_CHANGED_DURING_READ')

    handoff=('REMOTE_SHA_VISIBLE_UNREVIEWED' if expected_parent is None
             else 'REMOTE_UNCHANGED' if sha==expected_parent else 'PARENT_UNVERIFIED')
    return {
        'repository':repo, 'branch':branch, 'pull_request':pr_number,
        'remote_head_sha':sha, 'expected_parent_sha':expected_parent,
        'github_handoff_status':handoff, 'ci_status':ci,
        'workflow_path':expected_workflow, 'required_jobs':list(required_jobs),
        'run_id':run['id'] if run is not None else None,
        'run_attempt':run['run_attempt'] if run is not None else None,
        'review_status':'UNVERIFIED', 'changed_files_status':'UNVERIFIED',
        'artifact_status':'UNVERIFIED', 'advisory_only':True,
        'permissions':{'merge':False,'deploy':False,'dispatch':False,'hardware':False},
    }


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise EvidenceError('GITHUB_DUPLICATE_JSON_KEY')
        result[key]=value
    return result


def _invalid_constant(value):
    raise EvidenceError('GITHUB_INVALID_JSON_CONSTANT')


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise EvidenceError('GITHUB_REDIRECT_BLOCKED')


class GitHubGetOnlyTransport:
    """Optional GET-only HTTPS API transport for a separately approved runner.

    The token stays inside its existing trusted process/environment. No token
    creation, caching, printing, URL parameters, writes or authentication bypass.
    """
    def __init__(self, token=None, *, timeout=10):
        if token is not None and (type(token) is not str or not token or any(ord(c)<33 or ord(c)>126 for c in token)):
            raise EvidenceError('INVALID_AUTH_CONTEXT')
        if type(timeout) not in (int,float) or not math.isfinite(timeout) or timeout<=0:
            raise EvidenceError('INVALID_TIMEOUT')
        self._token=token
        self._timeout=timeout

    def __call__(self, route):
        if (type(route) is not str or _API_ROUTE.fullmatch(route) is None
                or '..' in route or '//' in route):
            raise EvidenceError('INVALID_API_ROUTE')
        headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}
        if self._token:
            headers['Authorization']='Bearer '+self._token
        request=Request('https://api.github.com'+route,headers=headers,method='GET')
        try:
            with build_opener(_RejectRedirects()).open(request,timeout=self._timeout) as res:
                data=res.read(1024*1024+1)
        except Exception as exc:
            raise EvidenceError('GITHUB_READ_FAILED') from exc
        if len(data)>1024*1024:
            raise EvidenceError('GITHUB_RESPONSE_TOO_LARGE')
        try:
            return json.loads(data.decode('utf-8'),object_pairs_hook=_unique_pairs,parse_constant=_invalid_constant)
        except (UnicodeError,ValueError) as exc:
            raise EvidenceError('GITHUB_INVALID_JSON') from exc


def main(argv=None, *, get_json=None):
    """Advisory-only CLI; exit 2 even on green CI to prevent gate misuse."""
    import argparse
    import os
    import sys
    parser=argparse.ArgumentParser(description='GET-only GitHub preflight; NEVER execution or merge authorization')
    parser.add_argument('--repository',required=True)
    parser.add_argument('--branch',required=True)
    parser.add_argument('--pr',type=int)
    parser.add_argument('--expected-base',help='Verbindlicher PR-Zielbranch (bei --pr erforderlich)')
    parser.add_argument('--expected-parent')
    parser.add_argument('--workflow',required=True,help='Exact workflow file path')
    parser.add_argument('--job',action='append',required=True,help='Exact required job name; repeat for each required job')
    parser.add_argument('--use-github-token',action='store_true',help='Explicitly use existing GITHUB_TOKEN for read-only access')
    args=parser.parse_args(argv)
    try:
        token=os.getenv('GITHUB_TOKEN') if args.use_github_token else None
        if args.use_github_token and not token and get_json is None:
            raise EvidenceError('MISSING_AUTH_CONTEXT')
        getter=get_json if get_json is not None else GitHubGetOnlyTransport(token)
        result=collect_readonly(getter,args.repository,args.branch,pr_number=args.pr,expected_parent=args.expected_parent,expected_base=args.expected_base,expected_workflow=args.workflow,required_jobs=args.job)
    except (EvidenceError,ValueError):
        import sys
        # Never print raw exception messages: transports may include secret context.
        result={
            'state':'EVIDENCE_UNVERIFIED','advisory_only':True,
            'permissions':{'merge':False,'deploy':False,'dispatch':False,'hardware':False},
            'error':'GITHUB_READ_FAILED',
        }
    sys.stdout.write(json.dumps(result,sort_keys=True,indent=2,ensure_ascii=False)+'\n')
    return 2


if __name__=='__main__':
    raise SystemExit(main())
