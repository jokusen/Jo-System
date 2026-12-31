# SPDX-License-Identifier: EUPL-1.2
"""Original JoLight self-test runner adapted to the public source checkout.

This is scoped software acceptance with the existing Python hardware guard
and NullOutput tests, not a physical/device qualification or a security sandbox.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD_DIR = Path(__file__).resolve().parent / "selftest_guard"
DEFAULT_TIME_BUDGET_S = 840
SCOPE = "public-jolight-hardware-free-software-v1"
# These are existing public regression suites, not newly generated substitutes.
# Tests requiring real loopback sockets/GUI/devices are covered separately in CI.
SUITES = (
    "test_safety_audit.py", "test_blackout_regression.py", "test_jolight_core_review.py",
    "test_jolight_fixture_profiles.py", "test_jolight_desktop_session.py",
    "test_jolight_setup_model.py", "test_jolight_room_editor_model.py",
    "test_jolight_simulator_review.py", "test_jolight_vision_observations.py",
    "test_lab_hardware_authorization.py", "test_lab_four_fixture_frame.py",
    "test_jolight_vision_autonomy.py", "test_jolight_vision_fusion.py",
    "test_jolight_spatial_planner.py", "test_jolight_recipe_learning.py",
    "test_jolight_audio.py",
)
QUICK_SUITES = SUITES[:4]


@dataclass
class StepResult:
    name: str
    command: list[str]
    status: str
    returncode: int | None
    duration_s: float
    required: bool
    note: str = ""
    log_file: str = ""

def _slug(name: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in name)
    return "-".join(part for part in cleaned.split("-") if part)[:80] or "step"

def _hardware_probe_command(py: str) -> list[str]:
    probe = (
        "import _socket\n"
        "import socket\n"
        "def expect_block(label, fn):\n"
        "    try:\n"
        "        fn()\n"
        "    except RuntimeError as exc:\n"
        "        assert 'hardware-free self-test blocked' in str(exc), (label, exc)\n"
        "        return\n"
        "    except Exception as exc:\n"
        "        raise AssertionError(f'{label} escaped guard with {type(exc).__name__}: {exc}') from exc\n"
        "    raise AssertionError(f'{label} was not blocked')\n"
        "s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\n"
        "try:\n"
        "    expect_block('connect', lambda: s.connect(('127.0.0.1',9)))\n"
        "    expect_block('send', lambda: s.send(b'x'))\n"
        "    expect_block('sendall', lambda: s.sendall(b'x'))\n"
        "    expect_block('sendto', lambda: s.sendto(b'x',('127.0.0.1',9)))\n"
        "    if hasattr(s, 'sendmsg'):\n"
        "        expect_block('sendmsg', lambda: s.sendmsg([b'x'], [], 0, ('127.0.0.1',9)))\n"
        "finally:\n"
        "    s.close()\n"
        "alias=socket.SocketType(socket.AF_INET,socket.SOCK_DGRAM)\n"
        "try:\n"
        "    expect_block('SocketType.sendto', lambda: alias.sendto(b'x',('127.0.0.1',9)))\n"
        "finally:\n"
        "    alias.close()\n"
        "low=_socket.socket(socket.AF_INET,socket.SOCK_DGRAM)\n"
        "try:\n"
        "    expect_block('_socket.socket.sendto', lambda: low.sendto(b'x',('127.0.0.1',9)))\n"
        "finally:\n"
        "    low.close()\n"
        "if hasattr(_socket, 'SocketType'):\n"
        "    low_alias=_socket.SocketType(socket.AF_INET,socket.SOCK_DGRAM)\n"
        "    try:\n"
        "        expect_block('_socket.SocketType.sendto', lambda: low_alias.sendto(b'x',('127.0.0.1',9)))\n"
        "    finally:\n"
        "        low_alias.close()\n"
        "base=_socket.socket.__base__\n"
        "base_socket=base(socket.AF_INET,socket.SOCK_DGRAM)\n"
        "try:\n"
        "    expect_block('_socket.socket.__base__.sendto', lambda: base_socket.sendto(b'x',('127.0.0.1',9)))\n"
        "finally:\n"
        "    base_socket.close()\n"
        "if hasattr(socket, 'socketpair'):\n"
        "    expect_block('socketpair', socket.socketpair)\n"
        "if hasattr(_socket, 'socketpair'):\n"
        "    expect_block('_socket.socketpair', _socket.socketpair)\n"
        "expect_block('socket.getaddrinfo', lambda: socket.getaddrinfo('example.invalid', 80))\n"
        "expect_block('socket.gethostbyname', lambda: socket.gethostbyname('example.invalid'))\n"
        "for name, args in (('getaddrinfo', ('example.invalid', 80)), ('gethostbyname', ('example.invalid',)), ('gethostbyname_ex', ('example.invalid',)), ('gethostbyaddr', ('127.0.0.1',)), ('getnameinfo', (('127.0.0.1', 80), 0))):\n"
        "    fn=getattr(_socket, name, None)\n"
        "    if fn is not None:\n"
        "        expect_block(f'_socket.{name}', lambda fn=fn, args=args: fn(*args))\n"
        "print('[PASS] hardware-free network guard active')\n"
    )
    return [py, "-c", probe]

def _prepare_output_dir(output_dir: Path) -> Path:
    """Only a new, explicit external report directory; never delete or overwrite."""
    path = Path(output_dir)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute report path without parent traversal required')
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('report path must not traverse symlinks')
    root = ROOT.resolve(strict=True)
    path = path.resolve(strict=False)
    if root == path or root in path.parents or path in root.parents:
        raise ValueError('report path must be outside the source checkout')
    if path.exists():
        raise ValueError('report directory already exists; choose a fresh path')
    path.mkdir(mode=0o700, exist_ok=False)
    return path


def _guarded_env(home: Path) -> dict[str, str]:
    """Minimal child environment and separate home; no inherited provider secrets."""
    env = {k: os.environ[k] for k in ('PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC') if k in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home),
               TMP=str(home), TEMP=str(home), TMPDIR=str(home),
               PYTHONPATH=str(GUARD_DIR), PYTHONNOUSERSITE='1', PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
               JOLIGHT_SELFTEST_HARDWARE_GUARD='1')
    return env


def _git_head() -> str | None:
    git = shutil.which('git')
    if not git or not (ROOT / '.git').exists():
        return None
    try:
        proc = subprocess.run([git, 'rev-parse', 'HEAD'], cwd=ROOT, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    value = (proc.stdout or '').strip().lower()
    return value if proc.returncode == 0 and re.fullmatch(r'[0-9a-f]{40}', value) else None


def _git_worktree_issue() -> str | None:
    """Check the original exact-source boundary in a disposable public checkout."""
    git = shutil.which('git')
    if not git or not (ROOT / '.git').exists():
        return 'Git metadata/tool unavailable'
    try:
        tracked = subprocess.run([git, 'status', '--porcelain=v1', '--untracked-files=no'],
                                 cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 timeout=15, check=False)
        untracked = subprocess.run([git, 'ls-files', '--others', '-z'], cwd=ROOT,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return 'Source status could not be inspected'
    if tracked.returncode or untracked.returncode:
        return 'Source status could not be inspected'
    if tracked.stdout.strip():
        return 'Tracked or staged modifications; tested bytes do not match HEAD'
    # No ignored config/import overlays are silently accepted. The explicit
    # report and isolated home are external to ROOT. Known bytecode caches are
    # also rejected: the acceptance uses tracked source with -B and no caches.
    if untracked.stdout:
        return 'Untracked or ignored checkout files; use a clean source checkout'
    return None


def _write_step_log(log_dir: Path, name: str, output: str) -> str:
    path = log_dir / f'{_slug(name)}.log'
    with path.open('x', encoding='utf-8', errors='replace') as f:
        f.write(output)
    return str(path.relative_to(log_dir.parent)).replace('\\', '/')


def _run_step(name: str, command: list[str], *, log_dir: Path, home: Path, timeout: int) -> StepResult:
    """Run only the fixed local suite; private log, bounded retained text and wall time."""
    start = time.monotonic()
    output = ''
    returncode = None
    note = ''
    try:
        # A fresh POSIX session owns the entire fixed test process group.
        proc = subprocess.Popen(command, cwd=ROOT, text=True, errors='replace',
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=_guarded_env(home), start_new_session=True)
        try:
            output, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            # Kill nested test commands as well as their immediate parent.
            # Fixed tests do not create new sessions; this is not an OS sandbox.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                output, _ = proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                output = exc.stdout.decode(errors='replace') if isinstance(exc.stdout, bytes) else (exc.stdout or '')
                if proc.stdout is not None:
                    proc.stdout.close()
                proc.wait(timeout=2)
            note = f'timeout after {timeout}s'
        output = output or ''
        returncode = proc.returncode
        # A pattern matching zero tests is not a successful acceptance.
        if not note and 'unittest' in command and not re.search(r'Ran [1-9][0-9]* tests?\b', output):
            note = 'no tests executed'
        elif not note and returncode:
            note = f'return code {returncode}'
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout.decode(errors='replace') if isinstance(exc.stdout, bytes) else (exc.stdout or '')
        note = f'timeout after {timeout}s'
    except OSError:
        note = 'could not start fixed step'
    if len(output) > 2_000_000:
        output = output[-2_000_000:]
        note = note or 'log exceeds retained output bound'
    if note:
        output += '\n[FAIL] ' + note + '\n'
    path = _write_step_log(log_dir, name, output)
    return StepResult(name, command, 'PASS' if returncode == 0 and not note else 'FAIL',
                      returncode, round(time.monotonic()-start,3), True, note, path)


def _write_reports(output: Path, results: list[StepResult], overall: str, started_at: str,
                   source_sha: str, *, hardware_guard_verified: bool, quick: bool) -> None:
    payload = {'schema':'jolight-selftest-v1','scope':SCOPE,'started_at':started_at,
               'overall':overall,'source_sha':source_sha,'hardware_guard_verified':hardware_guard_verified,
               'hardware_access':'not attempted; Python guard and NullOutput only' if hardware_guard_verified else 'unverified',
               'physical_acceptance':False,'full_repository_ci':False,'quick':quick,
               'python':sys.version.split()[0],'platform':sys.platform,
               'steps':[asdict(x) for x in results]}
    with (output/'selftest.json').open('x',encoding='utf-8') as f:
        json.dump(payload,f,ensure_ascii=False,indent=2);f.write('\n')
    lines=['# JoLight software acceptance','',f'Overall: {overall}',f'Source: `{source_sha}`',
           f'Scope: `{SCOPE}`','Python guard probe only; no physical acceptance or full repository CI.','',
           '| Step | Status | Duration | Log |','|---|---|---:|---|']
    lines.extend(f'| {x.name} | {x.status} | {x.duration_s:.3f}s | `{x.log_file}` |' for x in results)
    with (output/'selftest.md').open('x',encoding='utf-8') as f:f.write('\n'.join(lines)+'\n')


def main(argv=None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,required=True,help='fresh absolute report directory outside the source tree')
    parser.add_argument('--quick',action='store_true',help='only initial safety suites; always INCOMPLETE/nonzero')
    parser.add_argument('--time-budget',type=int,default=DEFAULT_TIME_BUDGET_S)
    args=parser.parse_args(argv)
    if args.time_budget <= 0:
        parser.error('time-budget must be positive')
    try:out=_prepare_output_dir(args.output_dir)
    except (OSError,ValueError) as exc:
        print(f'[FAIL] cannot create fresh report directory: {exc}',file=sys.stderr);return 1
    logs=out/'logs';logs.mkdir(mode=0o700)
    home=out/'isolated-home';home.mkdir(mode=0o700)
    started=time.strftime('%Y-%m-%dT%H:%M:%S%z')
    actual=_git_head();expected=os.environ.get('JOLIGHT_SOURCE_SHA','').strip().lower() or None
    results=[];deadline=time.monotonic()+args.time_budget
    problem=('POSIX process-group support required for bounded acceptance' if os.name != 'posix' else
             'Python optimization disables safety assertions' if sys.flags.optimize else
             'Git source revision missing or does not match expected SHA' if not actual or (expected and expected!=actual)
             else _git_worktree_issue())
    if problem:
        results.append(StepResult('Source/runtime preflight',[], 'FAIL',None,0.,True,problem))
        _write_reports(out,results,'FAIL',started,actual or 'unknown',hardware_guard_verified=False,quick=args.quick)
        print(f'[FAIL] {problem}');return 1
    def run(name,cmd,limit):
        remaining=int(deadline-time.monotonic())
        if remaining<=0:
            step=StepResult(name,cmd,'FAIL',None,0.,True,'global test deadline exhausted')
        else:step=_run_step(name,cmd,log_dir=logs,home=home,timeout=min(limit,remaining))
        results.append(step);print(f'{step.status:10} {name}');return step
    probe=run('Python hardware/network boundary probe',_hardware_probe_command(sys.executable),30)
    guard_ok=probe.status=='PASS'
    if guard_ok:
        for suite in (QUICK_SUITES if args.quick else SUITES):
            step=run(suite,[sys.executable,'-B','-m','unittest','discover','-s','tests','-p',suite,'-q'],120)
            if 'timeout' in step.note or 'deadline' in step.note:break
        if len(results)==1+len(QUICK_SUITES if args.quick else SUITES):
            run('Deployment import and NullOutput idle smoke', [sys.executable,'-B','-c',
                'from JoLight.app_ui import JoLightApp; from JoLight.engine import LightingEngine; '
                'from JoLight.outputs import NullOutput; from JoLight.simulator import example_setup; '
                'patch,room=example_setup(); engine=LightingEngine(patch,NullOutput(),room=room); '
                'assert not engine.state.output_enabled and not engine.state.show_active; '
                'assert engine.latest_intent.intensity==0 and engine.latest_intent.movement==0'],30)
    if guard_ok:
        start=time.monotonic()
        problem=('tested HEAD changed during acceptance' if _git_head()!=actual else _git_worktree_issue())
        results.append(StepResult('Source postflight',['git','rev-parse','HEAD'],
                       'FAIL' if problem else 'PASS',None,round(time.monotonic()-start,3),True,problem or ''))
    overall='FAIL' if any(x.status!='PASS' for x in results) else ('INCOMPLETE' if args.quick else 'PASS')
    _write_reports(out,results,overall,started,actual,hardware_guard_verified=guard_ok,quick=args.quick)
    print(f'JoLight software acceptance: {overall}\nReport: {out / "selftest.json"}')
    return 0 if overall=='PASS' else 1


if __name__=='__main__':
    raise SystemExit(main())
