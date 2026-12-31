"""One operator-authorized task through the EXISTING installed JoControl IPC.

No service, runner management, SQLite writer, new queue, retry or HTTP login.
A timeout preserves the admitted request; reusing that ID only reads/reconciles
its original job and never authorizes a fresh runner.
"""
import argparse,json,re,subprocess,sys,time
from pathlib import Path
CONTROL=Path('/home/jo-operator/jotasks-install-20261023/candidate-control/app')
INSTALL=Path('/usr/local/lib/jotasks-runner')

def validate_receipt(row,request):
    if row.get('status')!='done' or row.get('last_outcome')!='delivered' or row.get('result_truncated') is not False:raise ValueError('DELIVERY_NOT_PROVEN')
    r=json.loads(row['result_excerpt']);ci=r['ci']
    if (r.get('task_id')!=request or r.get('outcome')!='delivered' or r.get('cleanup_verified') is not True
        or r.get('ci_verified') is not True or r.get('tests')!={'answer_returns_42':True}
        or r.get('hardware_action')!='NONE' or ci.get('head')!=r['commit_sha']
        or ci.get('attempt')!=1 or ci.get('steps_verified') is not True
        or any(type(ci.get(k)) is not int or ci[k]<1 for k in ('run_id','job_id','runner_id'))):raise ValueError('CI_CLEANUP_RECEIPT')
    return r

def github(path):
    result=subprocess.run(['/usr/bin/gh','api','--hostname','github.com',path],capture_output=True,text=True,timeout=20)
    if result.returncode or len(result.stdout)>1000000:raise RuntimeError('GITHUB_READ_UNCONFIRMED')
    return json.loads(result.stdout)

def remote_receipt(r):
    repo=r['repository'];ci=r['ci']
    run=github('repos/'+repo+'/actions/runs/'+str(ci['run_id']))
    if run['head_sha']!=r['commit_sha'] or run['run_attempt']!=1 or run['status']!='completed' or run['conclusion']!='success':raise ValueError('EXACT_RUN_NOT_SUCCESS')
    jobs=github('repos/'+repo+'/actions/runs/'+str(ci['run_id'])+'/attempts/1/jobs?per_page=100')
    if jobs.get('total_count')!=1 or len(jobs.get('jobs',[]))!=1:raise ValueError('EXACT_JOB_COUNT')
    job=jobs['jobs'][0]
    if (job['id']!=ci['job_id'] or job['runner_id']!=ci['runner_id'] or job['head_sha']!=ci['head']
        or job['status']!='completed' or job['conclusion']!='success'
        or not job.get('steps') or any(s.get('status')!='completed' or s.get('conclusion') not in ('success','skipped') for s in job['steps'])):raise ValueError('EXACT_JOB_NOT_SUCCESS')
    runners=github('repos/'+repo+'/actions/runners?per_page=100')
    if runners.get('total_count')!=0 or runners.get('runners')!=[]:raise ValueError('REMOTE_RUNNER_CLEANUP_UNCONFIRMED')
    return dict(run_id=ci['run_id'],job_id=ci['job_id'],runner_id=ci['runner_id'],steps=[dict(name=s['name'],conclusion=s['conclusion']) for s in job['steps']],remote_runner_count=0)

def main():
    p=argparse.ArgumentParser();p.add_argument('--owner-head',required=True);p.add_argument('--request-id',required=True);a=p.parse_args()
    if not re.fullmatch('[0-9a-f]{40}',a.owner_head) or not re.fullmatch('[0-9a-f]{32}',a.request_id):raise ValueError('FIXED_INPUT')
    release=json.loads((INSTALL/'release.json').read_text())
    if release['owner_head']!=a.owner_head or github('repos/jo-reference-owner/JoTasks/pulls/44')['head']['sha']!=a.owner_head:raise ValueError('INSTALLED_REMOTE_HEAD_CHANGED')
    sys.path.insert(0,str(CONTROL))
    import jocontrol_queue,jocontrol_tasks
    data=dict(kind='software_acceptance_v1',title='',priority=50,repeat_seconds=0,request_id=a.request_id)
    job=jocontrol_queue.queue_job(data)
    if jocontrol_queue.queue_job(data)!=job:raise ValueError('DUPLICATE_NOT_IDEMPOTENT')
    deadline=time.monotonic()+1200
    while time.monotonic()<deadline:
        snapshot=jocontrol_tasks.tasks_snapshot()
        rows=[r for r in snapshot['jobs'] if r['id']==job]
        if len(rows)!=1:raise ValueError('JOCONTROL_JOB_NOT_VISIBLE')
        row=rows[0]
        if row['status']=='done':
            receipt=validate_receipt(row,a.request_id);remote=remote_receipt(receipt)
            print(json.dumps(dict(schema='jotasks-repeatable-ci-acceptance-v1',owner_head=a.owner_head,job_id=job,
                request_id=a.request_id,jocontrol_receipt=receipt,github=remote,evidence='installed JoControl module + IPC + snapshot; no browser claim',hardware_action='NONE'),sort_keys=True));return
        if row['status'] in ('failed','cancelled') or row['last_outcome'] in ('ci_failed','delivery_blocked','delivery_uncertain'):
            raise ValueError('TASK_BLOCKED_NO_REPLAY')
        time.sleep(3)
    raise TimeoutError('TASK_OUTCOME_UNCONFIRMED_NO_REPLAY')
if __name__=='__main__':main()
