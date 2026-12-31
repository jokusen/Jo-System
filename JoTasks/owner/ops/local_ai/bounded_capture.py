"""Bounded pipe capture for the one-use owned transient evaluation process."""
import os,selectors,subprocess,time

def capture(proc,*,stop,observe,wall_seconds=600,stdout_limit=8192,stderr_limit=65536):
 if not (0<wall_seconds<=3600 and 0<stdout_limit<=8192 and 0<stderr_limit<=65536):raise ValueError('LIMITS')
 start=time.monotonic();reason='COMPLETED';stopped=None;stop_succeeded=None
 buffers={'stdout':bytearray(),'stderr':bytearray()};seen={'stdout':0,'stderr':0}
 limits={'stdout':stdout_limit,'stderr':stderr_limit}
 def halt(why):
  nonlocal reason,stopped,stop_succeeded
  if stopped is not None:return
  reason=why;stopped=time.monotonic()
  try:stop();stop_succeeded=True
  except BaseException:
   stop_succeeded=False
   try:proc.kill()
   except OSError:pass
 with selectors.DefaultSelector() as sel:
  for name,stream in [('stdout',proc.stdout),('stderr',proc.stderr)]:
   os.set_blocking(stream.fileno(),False);sel.register(stream,selectors.EVENT_READ,name)
  try:
   while sel.get_map():
    if stopped is None:
     if time.monotonic()-start>=wall_seconds:halt('TIMED_OUT')
     else:
      try:observe()
      except BaseException:halt('OBSERVATION_FAILED')
    if stopped is not None and time.monotonic()-stopped>3:
     try:proc.kill()
     except OSError:pass
     break
    for key,unused in sel.select(0.1):
     block=os.read(key.fileobj.fileno(),4096)
     if not block:
      sel.unregister(key.fileobj);continue
     name=key.data;seen[name]+=len(block)
     remaining=limits[name]-len(buffers[name]);buffers[name].extend(block[:remaining])
     if seen[name]>limits[name]:halt('OUTPUT_LIMIT')
  except BaseException:halt('CAPTURE_INTERRUPTED')
  finally:
   for stream in [proc.stdout,proc.stderr]:stream.close()
 try:code=proc.wait(timeout=3)
 except subprocess.TimeoutExpired:
  halt('CLIENT_EXIT_UNCERTAIN')
  try:proc.kill();code=proc.wait(timeout=3)
  except (OSError,subprocess.TimeoutExpired):code=None
 return dict(reason=reason,returncode=code,stdout=bytes(buffers['stdout']),stderr=bytes(buffers['stderr']),
             observed_bytes=seen,stop_callback_succeeded=stop_succeeded,wall_seconds=round(time.monotonic()-start,3))
