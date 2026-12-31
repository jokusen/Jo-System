"""Model-free resource boundary probes. No weights, slots or services are changed.

Run manually under the existing 25%-CPU/8-GiB/Swap0 budget slice. The small
64-MiB child address-space cap is intentional; no large RAM allocation occurs.
"""
import json,subprocess,sys
from pathlib import Path
from ops.local_ai.evaluate import sandbox,SLICE

def check_limits(shared,child):
 try:
  quota,period=map(int,shared['cpu.max'].split())
  if not (0<quota and 0<period and quota/period<=0.25
          and shared['memory.max']=='8589934592' and shared['memory.swap.max']=='0'
          and 0<int(child['memory.max'])<=134217728 and child['memory.swap.max']=='0'
          and 0<int(child['pids.max'])<=16):raise ValueError('OFFLINE_PROBE_BUDGET_REQUIRED')
 except (KeyError,TypeError,ValueError):raise ValueError('OFFLINE_PROBE_BUDGET_REQUIRED') from None

def main():
 group=Path('/sys/fs/cgroup')/Path('/proc/self/cgroup').read_text().strip().split('0::',1)[1].lstrip('/')
 if not group.is_relative_to(SLICE) or group==SLICE:raise ValueError('OFFLINE_PROBE_SLICE_REQUIRED')
 shared={k:(SLICE/k).read_text().strip() for k in ['cpu.max','memory.max','memory.swap.max']}
 child={k:(group/k).read_text().strip() for k in ['memory.max','memory.swap.max','pids.max']}
 check_limits(shared,child)
 code='''import mmap,json,resource
resource.setrlimit(resource.RLIMIT_AS,(64*1024*1024,64*1024*1024))
a=mmap.mmap(-1,32*1024*1024)
small=mmap.mmap(-1,1024*1024)
try:
 b=mmap.mmap(-1,40*1024*1024)
except OSError:
 print(json.dumps(dict(small_allocation=True,large_allocation_rejected=True,as_bytes=resource.getrlimit(resource.RLIMIT_AS)[0],maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))
else:
 raise SystemExit('AS_BOUNDARY_NOT_ENFORCED')
'''
 base=sandbox()+['--remount-ro','/','/usr/bin/prlimit','--as=67108864','--cpu=1','--','/usr/bin/python3','-I','-c']
 p=subprocess.run(base+[code],capture_output=True,timeout=15,check=True)
 result={'schema':'jotasks-model-free-boundaries-v1','model_calls':0,'shared_limits':shared,'child_limits':child,'address_space':json.loads(p.stdout)}
 p=subprocess.run(base+['while True: pass'],capture_output=True,timeout=15)
 if p.returncode not in (-9,137):raise ValueError('CPU_BOUNDARY_NOT_ENFORCED:'+str(p.returncode))
 result['cpu_limit_exit']=p.returncode
 try:subprocess.run(base+['import time;time.sleep(2)'],capture_output=True,timeout=0.1)
 except subprocess.TimeoutExpired:result['timeout_enforced']=True
 else:raise ValueError('TIMEOUT_NOT_ENFORCED')
 print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
