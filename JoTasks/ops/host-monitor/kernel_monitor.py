#!/usr/bin/python3
# SPDX-License-Identifier: EUPL-1.2
"""Independent read-only kernel cursor and bounded aggregate observations."""
import collections
import errno
import json
import os
from pathlib import Path
import re
import subprocess
import time
import select

HEX = re.compile(rb"\\x([0-9a-fA-F]{2})")
def decode(raw):
    return HEX.sub(lambda m: bytes([int(m[1],16)]),raw)

def parse(raw):
    header,sep,body=raw.partition(b";")
    f=header.split(b",")
    if not sep or len(f)<4 or not all(x.isdigit() for x in f[:3]):
        raise ValueError("KMSG_FORMAT")
    return int(f[0])>>3,int(f[1]),int(f[2]),body.split(b"\n",1)[0]

def journal_bytes(v):
    if type(v) is str:return v.encode("utf-8")
    if type(v) is list and all(type(x) is int and 0<=x<=255 for x in v):
        return bytes(v)
    return None

def compare(chosen, rows, boot):
    index=collections.defaultdict(list)
    for v in rows:
        t=v.get("_SOURCE_MONOTONIC_TIMESTAMP")
        msg=journal_bytes(v.get("MESSAGE"))
        if v.get("_BOOT_ID")==boot and str(t).isdigit() and msg is not None:
            index[int(t)].append(msg)
    counts=collections.Counter()
    for facility,seq,stamp,raw in chosen:
        if facility!=0:
            counts["non_kernel_facility"]+=1
            continue
        counts["kernel_compared"]+=1
        candidates=index[stamp]
        if not candidates:
            counts["timestamp_missing"]+=1
        elif raw in candidates:
            counts["exact_raw_match"]+=1
            candidates.remove(raw)
        elif decode(raw) in candidates:
            counts["decoded_match"]+=1
            candidates.remove(decode(raw))
        else:
            counts["timestamp_present_text_differs"]+=1
    return {k:counts[k] for k in ("non_kernel_facility","kernel_compared","timestamp_missing","exact_raw_match","decoded_match","timestamp_present_text_differs")}


# Only finite, independently observed windows are described. This is
# not a statement about all prior/future kernel activity or host safety.
WINDOW_US = 60_000_000
MAX_BASELINE_RECORDS = 20000
MAX_BASELINE_BYTES = 16*1024*1024
MAX_DRAIN_SECONDS = 2
ERROR_MARKERS = re.compile(
    rb"(?:I/O error|buffer I/O|blk_update_request|medium error|uncorrectable|"
    rb"filesystem error|EXT4-fs error|BTRFS error|XFS.*(?:error|corruption)|"
    rb"nvme.*(?:timeout|reset|abort)|ata[0-9].*(?:failed|error|reset)|"
    rb"lost [0-9]+ (?:kernel |audit )?(?:messages|records)|"
    rb"missed [0-9]+ (?:kernel )?messages|messages? suppressed|"
    rb"out of memory|kernel panic|BUG:|soft lockup|hard lockup)",re.I)

def record_priority(raw):
    priority=raw.split(b",",1)[0]
    if not priority.isdigit() or len(priority)>3 or int(priority)>191:
        raise ValueError("PRIORITY")
    return int(priority)

def journal_window(rows,boot,start,end):
    """Select both sides of the same timestamp window; reject ambiguity."""
    selected=[]
    for row in rows:
        if row.get("_BOOT_ID")!=boot or row.get("_TRANSPORT")!="kernel":
            raise ValueError("JOURNAL_PROVENANCE")
        stamp=row.get("_SOURCE_MONOTONIC_TIMESTAMP")
        facility=row.get("SYSLOG_FACILITY")
        priority=row.get("PRIORITY")
        if (type(stamp) is not str or not stamp.isascii() or not stamp.isdecimal()
                or len(stamp)>20 or type(facility) is not str or not facility.isascii()
                or not facility.isdecimal() or len(facility)>2 or int(facility)>23 or facility!=str(int(facility))
                or type(priority) is not str or priority not in tuple(str(i) for i in range(8))):
            raise ValueError("JOURNAL_METADATA")
        if not start<int(stamp)<=end or facility!="0":
            continue
        msg=journal_bytes(row.get("MESSAGE"))
        if msg is None:raise ValueError("JOURNAL_MESSAGE")
        selected.append((int(stamp),int(priority),msg))
    return selected

def equivalent_window(records,rows,boot,start,end):
    actual=collections.Counter(journal_window(rows,boot,start,end))
    for priority,record in records:
        facility,seq,stamp,raw=record
        if facility!=0:continue
        exact=(stamp,priority&7,raw)
        decoded=(stamp,priority&7,decode(raw))
        key=exact if actual[exact] else decoded
        if not actual[key]:raise ValueError("WINDOW_MISMATCH")
        actual[key]-=1
    if any(actual.values()):raise ValueError("WINDOW_EXTRA_JOURNAL_RECORD")

def concerning(priority,record):
    # All kernel errors and explicitly selected loss/storage/lockup markers.
    # This classifier is conservative, not a complete hardware diagnosis.
    return record[0]==0 and ((priority&7)<=3 or bool(ERROR_MARKERS.search(decode(record[3]))))

def mono_us():
    return time.monotonic_ns()//1000

def clock_relation():
    return (time.time_ns()//1000-mono_us(),
            time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000-mono_us())

def drain(fd,accept,limit,byte_limit):
    deadline=time.monotonic()+MAX_DRAIN_SECONDS
    count=size=0
    while time.monotonic()<deadline:
        before=mono_us()
        try:raw=os.read(fd,65536)
        except BlockingIOError:return before
        if not raw:raise ValueError("STREAM_ENDED")
        count+=1;size+=len(raw)
        if count>limit or size>byte_limit:raise ValueError("DRAIN_LIMIT")
        accept(raw)
    raise ValueError("DRAIN_TIMEOUT")

INTERVAL = 60
SETTLE = 5
MAX_RECORDS = 4096
MAX_BYTES = 8*1024*1024
JOURNAL_LIMIT = 20000
MAX_OUTPUT = 16*1024*1024
MAX_QUERY_SECONDS = 12

class Monitor:
    def __init__(self):
        self.previous = None
        self.verified_cutoff = None
        self.pending = []
        self.pending_bytes = 0
        self.failed = None
        self.windows = 0
        self.compared = 0
        self.gaps = 0
        self.baseline = None
        self.qualification_end = None
        self.qualification_start = None
        self.qualification_boot_end = None
        self.priorities = {}
        self.errors = 0

    def establish_baseline(self,fd):
        # Read the available ring, not SEEK_END. Historical contents are
        # discarded; the last observed sequence anchors the future cursor.
        def anchor(raw):
            r=parse(raw)
            record_priority(raw)
            if self.previous is not None and r[1]!=self.previous+1:
                raise ValueError("BASELINE_SEQUENCE")
            self.previous=r[1]
        bound=drain(fd,anchor,MAX_BASELINE_RECORDS,MAX_BASELINE_BYTES)
        if self.previous is None:raise ValueError("BASELINE_EMPTY")
        self.baseline=self.verified_cutoff=bound

    def verify_window(self,cutoff,rows,boot,drained_through,boot_offset_us):
        if self.failed:return
        if (self.baseline is None or self.verified_cutoff is None
                or not self.verified_cutoff<cutoff<=drained_through
                or type(boot_offset_us) is not int or boot_offset_us<0):
            self.fail("WINDOW_BOUNDARY");return
        start=self.verified_cutoff
        ready=[r for r,size in self.pending if r[2]<=cutoff]
        try:
            records=[(self.priorities[r[1]],r) for r in ready]
            equivalent_window(records,rows,boot,start,cutoff)
        except (ValueError,TypeError,KeyError):
            self.fail("WINDOW_MISMATCH");return
        self.errors+=sum(concerning(priority,r) for priority,r in records)
        self.compared+=sum(r[0]==0 for r in ready)
        for r in ready:self.priorities.pop(r[1],None)
        self.pending=[(r,size) for r,size in self.pending if r[2]>cutoff]
        self.pending_bytes=sum(size for _,size in self.pending)
        self.verified_cutoff=cutoff
        self.qualification_start=self.baseline
        self.qualification_end=cutoff
        self.qualification_boot_end=cutoff+boot_offset_us

    def qualification(self):
        # A quiet, anchored and reconciled interval is valid observation.
        # Error counts are cumulative for this epoch; no automatic clearing.
        valid=(not self.failed and self.qualification_start is not None
               and self.qualification_end is not None
               and self.qualification_end-self.qualification_start>=WINDOW_US)
        return dict(schema="jotasks-kernel-window-v2",qualified_window=bool(valid),
                    start_us=self.qualification_start if valid else None,
                    end_us=self.qualification_end if valid else None,
                    end_boot_us=self.qualification_boot_end if valid else None,
                    error_count=self.errors,authorizes_execution=False)

    def fail(self, reason):
        if self.failed is None:
            self.failed = reason

    def ingest(self, raw):
        if self.failed:
            return
        try:
            r = parse(raw)
            priority=record_priority(raw)
        except (ValueError,TypeError):
            self.fail("RECORD_FORMAT")
            return
        if self.previous is not None and r[1] != self.previous+1:
            self.gaps += 1
            self.fail("SEQUENCE_GAP")
            return
        self.previous = r[1]
        if self.verified_cutoff is not None and r[2]<=self.verified_cutoff:
            self.fail("LATE_RECORD")
            return
        if len(self.pending)>=MAX_RECORDS or self.pending_bytes+len(raw)>MAX_BYTES:
            self.fail("BUFFER_LIMIT")
            return
        self.pending.append((r,len(raw)))
        self.pending_bytes += len(raw)
        self.priorities[r[1]]=priority

    def verify(self, cutoff, rows, boot):
        if self.failed:
            return
        ready=[r for r,size in self.pending if r[2]<=cutoff]
        if not ready:
            return
        counts=compare(ready,rows,boot)
        if (counts["timestamp_missing"] or counts["timestamp_present_text_differs"]
                or counts["exact_raw_match"]+counts["decoded_match"]!=counts["kernel_compared"]):
            self.fail("JOURNAL_MISMATCH")
            return
        for r in ready:self.priorities.pop(r[1],None)
        self.pending=[(r,size) for r,size in self.pending if r[2]>cutoff]
        self.pending_bytes=sum(size for _,size in self.pending)
        self.compared+=counts["kernel_compared"]
        self.verified_cutoff=cutoff

    def report(self, elapsed):
        self.windows+=1
        return dict(schema="jotasks-kernel-observation-v1",
            mode="observation_only", elapsed_seconds=int(elapsed),
            windows=self.windows, kernel_compared=self.compared,
            pending=len(self.pending), sequence_gaps=self.gaps,
            status="UNVERIFIED" if self.failed else
                ("PENDING_VERIFICATION" if self.pending else
                 "OBSERVED_MATCHES" if self.compared else "NO_KERNEL_ACTIVITY"),
            reason=self.failed, authorizes_execution=False,
            host_receipt_created=False, continuous_capture_proven=False,
            qualification=self.qualification())

def _unique(pairs):
    value=dict(pairs)
    if len(value)!=len(pairs):
        raise ValueError("DUPLICATE_JOURNAL_FIELD")
    return value

def _invalid_constant(_):
    raise ValueError("INVALID_JOURNAL_CONSTANT")

def journal_rows(since):
    # Bounded by entry count and by bytes read; never persist message bodies.
    cmd=["/usr/bin/journalctl","-b","-k","--since",f"@{since}",
        "--no-pager","-o","json","--output-fields=_BOOT_ID,_SOURCE_MONOTONIC_TIMESTAMP,_TRANSPORT,SYSLOG_FACILITY,PRIORITY,MESSAGE",
        "-n",str(JOURNAL_LIMIT)]
    # Nonblocking pipe reads keep output in RAM and cap even giant records.
    p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    data=bytearray()
    deadline=time.monotonic()+MAX_QUERY_SECONDS
    try:
        fd=p.stdout.fileno()
        os.set_blocking(fd,False)
        poll=select.poll();poll.register(fd,select.POLLIN|select.POLLHUP|select.POLLERR)
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ValueError("JOURNAL_TIMEOUT")
            if not poll.poll(max(1,int(remaining*1000))):continue
            try:chunk=os.read(fd,min(65536,MAX_OUTPUT+1-len(data)))
            except BlockingIOError:continue
            if not chunk:break
            data.extend(chunk)
            if len(data)>MAX_OUTPUT:raise ValueError("JOURNAL_OUTPUT_LIMIT")
        if p.wait(timeout=max(.01,deadline-time.monotonic()))!=0:
            raise ValueError("JOURNAL_ERROR")
        rows=[json.loads(line,object_pairs_hook=_unique,parse_constant=_invalid_constant) for line in data.splitlines()]
        if len(rows)>=JOURNAL_LIMIT:raise ValueError("JOURNAL_ENTRY_LIMIT")
        if any(type(r) is not dict for r in rows):raise ValueError("JOURNAL_RECORD_FORMAT")
        return rows
    finally:
        if p.poll() is None:p.kill();p.wait(timeout=2)
        p.stdout.close()

def main():
    if not hasattr(os,"geteuid") or not hasattr(select,"poll") or os.geteuid()!=0:
        print("LOCAL_ROOT_REQUIRED_READ_ONLY")
        return 2
    bootfile=Path("/proc/sys/kernel/random/boot_id")
    boot=bootfile.read_text().strip().replace("-","")
    fd=os.open("/dev/kmsg",os.O_RDONLY|os.O_NONBLOCK|os.O_CLOEXEC)
    m=Monitor()
    try:
        os.lseek(fd,0,os.SEEK_SET)
        try:m.establish_baseline(fd)
        except (OSError,ValueError,TypeError):
            m.fail("BASELINE_UNVERIFIED")
        start=time.monotonic()
        relation=clock_relation()
        offset=relation[0]/1000000
        deadline=start+INTERVAL
        poll=select.poll();poll.register(fd,select.POLLIN|select.POLLERR|select.POLLHUP)
        print(json.dumps(dict(schema="jotasks-kernel-observation-v1",
            status="STARTING",authorizes_execution=False)),flush=True)
        while not m.failed:
            now=time.monotonic()
            if now>=deadline:
                if bootfile.read_text().strip().replace("-","")!=boot:
                    m.fail("BOOT_CHANGED")
                elif any(abs(a-b)>2_000_000 for a,b in zip(clock_relation(),relation)):
                    m.fail("CLOCK_CHANGED")
                elif now-deadline>2:
                    m.fail("OBSERVATION_DELAY")
                else:
                    cutoff=int((now-SETTLE)*1e6)
                    try:
                        drained=drain(fd,m.ingest,MAX_RECORDS,MAX_BYTES)
                        if not m.failed:
                            since=max(0,int(offset+m.verified_cutoff/1e6)-60)
                            rows=journal_rows(since)
                            # Catch any delayed arrival before asserting a boundary.
                            drained=drain(fd,m.ingest,MAX_RECORDS,MAX_BYTES)
                            if any(abs(a-b)>2_000_000 for a,b in zip(clock_relation(),relation)):
                                m.fail("CLOCK_CHANGED")
                            else:m.verify_window(cutoff,rows,boot,drained,max(0,relation[1]))
                    except (OSError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
                        m.fail("WINDOW_UNVERIFIED")
                print(json.dumps(m.report(now-start),sort_keys=True),flush=True)
                if m.failed:return 1
                deadline+=INTERVAL
                continue
            events=poll.poll(max(1,min(1000,int((deadline-now)*1000))))
            if any(flags & (select.POLLHUP|select.POLLNVAL) for _,flags in events):
                m.fail("STREAM_UNAVAILABLE");break
            if not events:continue
            while time.monotonic()<deadline and not m.failed:
                try:raw=os.read(fd,65536)
                except BlockingIOError:break
                except OSError as e:
                    if e.errno==errno.EPIPE:
                        m.gaps+=1;m.fail("RING_OVERRUN");break
                    m.fail("STREAM_READ_FAILED");break
                if not raw:m.fail("STREAM_ENDED");break
                m.ingest(raw)
        print(json.dumps(m.report(time.monotonic()-start),sort_keys=True),flush=True)
        return 1
    finally:os.close(fd)

if __name__=="__main__":raise SystemExit(main())
