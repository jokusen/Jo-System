# SPDX-License-Identifier: EUPL-1.2
"""Original Windows source launch workflow, adapted to the public JoLight app.

Install into a fresh user-selected venv; start only the existing NullOutput
preview. Device setup and deployment are separate actions, never implicit.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
REQUIREMENTS=ROOT/'JoLight/requirements-windows-source.txt'
SUITES=('test_jolight_file_identity.py','test_music_lab_setup_copy.py','test_jolight_desktop_session.py','test_jolight_desktop_ui.py','test_public_vision_lab_ui.py')


def external_directory(path: Path, *, existing: bool) -> Path:
    path=Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute path without parent traversal required')
    for component in (path,*path.parents):
        try: info=component.lstat()
        except FileNotFoundError: continue
        # Windows junctions and other reparse points are not silently followed.
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0) & 0x400:
            raise ValueError('linked or reparse-point directory refused')
    path=path.resolve(strict=False)
    if path==ROOT or ROOT in path.parents or path in ROOT.parents:
        raise ValueError('choose a separate directory outside the source checkout')
    if existing:
        if not path.is_dir(): raise ValueError('existing separate directory required')
    elif path.exists() or not path.parent.is_dir():
        raise ValueError('fresh environment path with existing parent required')
    return path


def reserve_venv(path: Path) -> Path:
    path=external_directory(path,existing=False)
    path.mkdir(mode=0o700,exist_ok=False)
    return path


def clean_env():
    # Windows system and user directory variables are needed by Tk, Python
    # and DLL loading. Do not pass Python overlays or provider credentials.
    selected=('PATH','SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','TEMP','TMP',
              'HOME','USERPROFILE','APPDATA','LOCALAPPDATA','HOMEDRIVE','HOMEPATH',
              'SYSTEMDRIVE','PROGRAMDATA','PROGRAMFILES','PROGRAMFILES(X86)')
    env={k:os.environ[k] for k in selected if k in os.environ}
    env.update(PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',
               PIP_CONFIG_FILE=os.devnull)
    return env


def call(command: list[str]) -> int:
    return subprocess.run(command,cwd=ROOT,env=clean_env(),check=False).returncode


def install(path: Path) -> int:
    if sys.prefix != sys.base_prefix:
        raise ValueError('select a base Python installation for creating the new venv')
    dest=reserve_venv(path)
    # The reserved directory is new; no --clear, no upgrade of global Python.
    code=call([sys.executable,'-I','-B','-m','venv',str(dest)])
    if code: return code
    python=dest/'Scripts/python.exe'
    if not python.is_file(): raise ValueError('Windows venv Python missing')
    code=call([str(python),'-I','-B','-m','pip','--isolated','--disable-pip-version-check',
               'install','--no-input','-r',str(REQUIREMENTS)])
    if code: return code
    # Import the actual desktop before reporting an install success.
    code=call([str(python),'-s','-B','-c','import tkinter; from JoLight.app_ui import JoLightApp'])
    if code: return code
    # Prove these are source-preview dependencies, not runtime device access.
    return call([str(python),'-s','-B','-m','JoLight.doctor','--strict'])


def launch(action: str, *, private_root: Path | None=None) -> int:
    prefix=[sys.executable,'-s','-B','-m']
    if action=='start':
        if private_root is None: raise ValueError('explicit private working directory required')
        root=external_directory(private_root,existing=True)
        runtime=Path(sys.prefix).resolve()
        if root==runtime or runtime in root.parents or root in runtime.parents:
            raise ValueError('private state and Python environment must be separate')
        # Never pass an Art-Net target, a live setup, or a hardware command.
        return call(prefix+['JoLight.app_ui','--private-root',str(root)])
    if action=='doctor':
        return call(prefix+['JoLight.doctor','--strict'])
    if action=='test':
        for suite in SUITES:
            result=subprocess.run(prefix+['unittest','discover','-s','tests','-p',suite,'-v'],
                                  cwd=ROOT,env=clean_env(),check=False,text=True,errors='replace',
                                  stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            output=result.stdout or ''
            print(output,end='')
            if result.returncode: return result.returncode
            if not re.search(r'Ran [1-9][0-9]* tests?\b',output):
                print(f'No tests discovered in {suite}',file=sys.stderr);return 1
        return 0
    raise ValueError('unknown source-launch action')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    actions=parser.add_subparsers(dest='action',required=True)
    actions.add_parser('install').add_argument('--venv',type=Path,required=True)
    actions.add_parser('start').add_argument('--private-root',type=Path,required=True)
    actions.add_parser('doctor');actions.add_parser('test')
    args=parser.parse_args(argv)
    try:
        if os.name!='nt' or sys.version_info<(3,11):
            raise ValueError('Windows and Python 3.11 or newer required')
        if args.action=='install': return install(args.venv)
        if sys.prefix==sys.base_prefix:
            raise ValueError('use the Python executable from the dedicated source venv')
        # Do not let a hand-created venv inside the repository write package or
        # private state into version-controlled source.
        external_directory(Path(sys.prefix),existing=True)
        return launch(args.action,private_root=getattr(args,'private_root',None))
    except (ValueError,OSError) as exc:
        print(f'JoLight source launcher: {exc}',file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
