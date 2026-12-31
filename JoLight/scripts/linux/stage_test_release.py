# SPDX-License-Identifier: EUPL-1.2
"""Exact local Git test staging, adapted from the original Linux stage runner.

Only use a trusted local source repository and commit. Executes that commit's
existing software acceptance suite; this is not an OS sandbox or a deployment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys

SAFE_TOOL_PATH = '/usr/local/bin:/usr/bin:/bin'
GIT = shutil.which('git', path=SAFE_TOOL_PATH)


def clean_git_env():
    return {'PATH': SAFE_TOOL_PATH, 'HOME': '/nonexistent', 'LC_ALL': 'C.UTF-8',
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': '/dev/null',
            'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_TERMINAL_PROMPT': '0',
            'GIT_ALLOW_PROTOCOL': 'file'}


def git(repo: Path, *args: str) -> bytes:
    if GIT is None:
        raise ValueError('Git unavailable')
    result = subprocess.run([GIT, '-c', 'core.hooksPath=/dev/null', '-C', str(repo), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            env=clean_git_env(), timeout=120, check=False)
    if result.returncode:
        raise ValueError(f'Git {args[0]} failed: {result.stderr.decode(errors="replace")[-400:]}')
    return result.stdout


def absolute_no_links(path: Path) -> Path:
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute paths without parent traversal required')
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('symlinked source or staging path refused')
    return path.resolve(strict=False)


def tree_blobs(repo: Path, sha: str):
    """Only normal tracked files; no symlinks, submodules or unsafe path names."""
    result = {}
    for entry in git(repo, 'ls-tree', '-r', '-z', sha).split(b'\0'):
        if not entry:
            continue
        metadata, raw_path = entry.split(b'\t', 1)
        mode, kind, oid = metadata.decode('ascii').split()
        path = raw_path.decode('utf-8', errors='strict')
        parts = PurePosixPath(path).parts
        if (mode not in ('100644', '100755') or kind != 'blob' or
                not re.fullmatch(r'[0-9a-f]{40}', oid) or not parts or
                path.startswith('/') or '\\' in path or
                any(p in ('.', '..', '.git') for p in path.split('/')) or
                any(ord(c) < 32 or ord(c) == 127 for c in path) or path in result):
            raise ValueError('unsupported tracked entry; only ordinary Git blobs may be staged')
        result[path] = (mode, oid)
    if not result or 'JoLight/software_acceptance.py' not in result:
        raise ValueError('selected commit does not contain the public JoLight acceptance runner')
    return result


def git_blob_sha(path: Path) -> str:
    before = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('nonregular staged file')
    h = hashlib.sha1(f'blob {before.st_size}\0'.encode('ascii'), usedforsecurity=False)
    count = 0
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            count += len(chunk); h.update(chunk)
    after = path.stat(follow_symlinks=False)
    if count != before.st_size or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('staged file changed during verification')
    return h.hexdigest()


def verify_tree(root: Path, expected, *, git_pointer: bool, sealed: bool = False) -> None:
    observed = set()
    expected_dirs = {str(parent) for name in expected for parent in PurePosixPath(name).parents if str(parent) != '.'}
    for directory, dirs, names in os.walk(root, followlinks=False):
        base = Path(directory)
        if base.is_symlink() or (sealed and base.stat().st_mode & 0o222):
            raise ValueError('symlink or writable sealed directory')
        for name in dirs:
            child = base / name
            if child.is_symlink() or child.relative_to(root).as_posix() not in expected_dirs:
                raise ValueError('unexpected staged directory')
        for name in names:
            child = base / name
            relative = child.relative_to(root).as_posix()
            if git_pointer and relative == '.git':
                if child.is_symlink() or not child.is_file():
                    raise ValueError('unexpected Git pointer')
                continue
            if relative not in expected or child.is_symlink():
                raise ValueError('unexpected staged file')
            mode, oid = expected[relative]
            bits = child.stat(follow_symlinks=False).st_mode
            if bool(bits & stat.S_IXUSR) != (mode == '100755') or (sealed and bits & 0o222):
                raise ValueError('staged file mode differs from exact Git blob')
            if git_blob_sha(child) != oid:
                raise ValueError('staged file bytes differ from exact Git blob')
            observed.add(relative)
    if observed != set(expected):
        raise ValueError('incomplete staged tree')


def seal(root: Path):
    for directory, dirs, names in os.walk(root, topdown=False, followlinks=False):
        base = Path(directory)
        for name in names:
            f = base / name
            f.chmod(f.stat(follow_symlinks=False).st_mode & ~0o222, follow_symlinks=False)
        base.chmod(base.stat().st_mode & ~0o222)


def stage(source: Path, sha: str, dest: Path):
    if not sys.platform.startswith('linux') or not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise ValueError('Linux and exact 40-character commit SHA required')
    source, dest = absolute_no_links(source), absolute_no_links(dest)
    if dest.exists() or not dest.parent.is_dir() or dest == source or source in dest.parents:
        raise ValueError('choose a new dedicated staging directory outside the source checkout')
    if not source.is_dir() or Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()) != source:
        raise ValueError('source must be a trusted local Git checkout root')
    if git(source, 'rev-parse', '--verify', sha + '^{commit}').decode().strip() != sha:
        raise ValueError('source SHA mismatch')
    expected = tree_blobs(source, sha)
    expected_tree = git(source, 'rev-parse', sha + '^{tree}').decode().strip()
    # No pre-existing path can be replaced. The private root is kept for local
    # diagnostics on failure; no previous release or live location is touched.
    dest.mkdir(mode=0o700, exist_ok=False)
    releases=dest/'releases'; releases.mkdir(mode=0o700)
    incoming, metadata, report = releases/'.incoming', dest/'git-metadata', dest/'acceptance'
    incoming.mkdir(mode=0o700)
    git(dest, 'init', '-q', '--separate-git-dir', str(metadata), str(incoming))
    git(incoming, 'config', 'core.autocrlf', 'false')
    git(incoming, 'fetch', '-q', '--depth=1', '--no-tags', '--no-recurse-submodules', '--', str(source), sha)
    git(incoming, 'checkout', '-q', '--detach', sha)
    if (git(incoming,'rev-parse','HEAD').decode().strip() != sha or
            git(incoming,'rev-parse','HEAD^{tree}').decode().strip() != expected_tree):
        raise ValueError('staged Git source mismatch')
    verify_tree(incoming, expected, git_pointer=True)
    home = dest/'driver-home'; home.mkdir(mode=0o700)
    env = {'PATH':SAFE_TOOL_PATH, 'HOME':str(home), 'USERPROFILE':str(home),
           'PYTHONNOUSERSITE':'1', 'PYTHONDONTWRITEBYTECODE':'1', 'PYTHONUTF8':'1',
           'JOLIGHT_SOURCE_SHA':sha, 'GIT_CONFIG_NOSYSTEM':'1', 'GIT_CONFIG_GLOBAL':'/dev/null',
           'GIT_NO_REPLACE_OBJECTS':'1'}
    result = subprocess.run([sys.executable,'-s','-B','-m','JoLight.software_acceptance',
                             '--output-dir',str(report)],cwd=incoming,env=env,check=False)
    if result.returncode:
        raise ValueError('scoped software acceptance failed; see private local report')
    evidence = json.loads((report/'selftest.json').read_text(encoding='utf-8'))
    if (evidence.get('overall')!='PASS' or evidence.get('source_sha')!=sha or
            evidence.get('hardware_guard_verified') is not True or evidence.get('physical_acceptance') is not False or
            evidence.get('full_repository_ci') is not False or evidence.get('quick') is not False or
            not isinstance(evidence.get('steps'),list) or len(evidence['steps'])!=19 or
            any(not isinstance(s,dict) or s.get('status')!='PASS' for s in evidence['steps'])):
        raise ValueError('missing or contradictory scoped acceptance evidence')
    if git(incoming,'rev-parse','HEAD').decode().strip()!=sha:
        raise ValueError('staged HEAD changed after acceptance')
    verify_tree(incoming, expected, git_pointer=True)
    # Only delete metadata created in this invocation's fresh private root.
    # The source snapshot has no private Git history, refs or remotes.
    (incoming/'.git').unlink()
    shutil.rmtree(metadata)
    verify_tree(incoming, expected, git_pointer=False)
    seal(incoming)
    verify_tree(incoming, expected, git_pointer=False, sealed=True)
    final=releases/sha
    incoming.rename(final)
    receipt={'status':'PASS','source_sha':sha,'tree_sha':expected_tree,
             'verified_blobs':len(expected),'started':False,
             'physical_acceptance':False,'full_repository_ci':False,
             'software_acceptance':'acceptance/selftest.json','release':f'releases/{sha}'}
    with (dest/'stage.json').open('x',encoding='utf-8') as file:
        json.dump(receipt,file,indent=2);file.write('\n')
    print(f'JOLIGHT_LINUX_TEST_STAGE_PASS sha={sha} ({len(expected)} blobs; not started)')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_repo',type=Path);parser.add_argument('exact_sha')
    parser.add_argument('release_root',type=Path)
    args=parser.parse_args(argv)
    try:
        stage(args.source_repo,args.exact_sha,args.release_root)
    except (ValueError,OSError,subprocess.SubprocessError,UnicodeError) as exc:
        print(f'JoLight staging refused: {exc}',file=sys.stderr);return 1
    return 0

if __name__=='__main__':
    raise SystemExit(main())
