"""Offline-only CI contract for a future fixed intervals.py acceptance PR.

This module cannot perform GitHub writes, enable a runner, or attest sandbox,
functional correctness or review. It defines a pinned, static-only workflow for
the pre-existing disposable test repository. Not installed in that repository.
"""
import hashlib
import re

REPOSITORY = 'jo-reference-owner/jotasks-reference-smoke'
REPOSITORY_ID = 990000000007
BASE_BRANCH = 'main'
BASELINE_SHA = 'bb398de2daf939db49e6a18c614bb98a3fd9788b'
SMOKE_WORKFLOW_BLOB = '30f6edfaf66624866989efd5aefefeb9d9f0e5dd'
INTERVALS_WORKFLOW_BLOB = '91529fea1dd5dd19ef506570cf82173dbab41d3b'
WORKFLOW_PATH = '.github/workflows/intervals.yml'
SOURCE_PATH = 'intervals.py'
SAFE_WORKFLOW = """name: JoTasks intervals static verification
on:
  pull_request:
    branches: [main]
permissions:
  contents: read
jobs:
  intervals-static:
    if: github.repository == 'jo-reference-owner/jotasks-reference-smoke' && github.event.pull_request.head.repo.full_name == github.repository && github.event.pull_request.base.ref == 'main' && startsWith(github.event.pull_request.head.ref, 'feature/jotasks-intervals-')
    runs-on: ubuntu-latest
    timeout-minutes: 3
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          fetch-depth: 0
          persist-credentials: false
      - name: Verify exact head and static source only
        env:
          EXPECTED_HEAD: ${{ github.event.pull_request.head.sha }}
          EXPECTED_BASE: ${{ github.event.pull_request.base.sha }}
        run: |
          python3 -I - <<'PY'
          import ast
          import os
          from pathlib import Path
          import subprocess
          head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
          assert head == os.environ['EXPECTED_HEAD']
          delta = subprocess.check_output(['git', 'diff', '--name-status',
                                           os.environ['EXPECTED_BASE'], head],
                                          text=True).splitlines()
          assert delta == ['A\\tintervals.py']
          index = subprocess.check_output(['git', 'ls-files', '--stage', '--',
                                            'intervals.py'], text=True)
          assert index.startswith('100644 ')
          path = Path('intervals.py')
          assert path.is_file() and not path.is_symlink()
          source = path.read_bytes()
          assert 0 < len(source) <= 4096
          tree = ast.parse(source, filename='intervals.py')
          assert len(tree.body) == 1
          node = tree.body[0]
          assert isinstance(node, ast.FunctionDef)
          assert node.name == 'merge_intervals'
          assert not node.decorator_list and not node.returns
          assert len(node.args.posonlyargs) == 0
          assert len(node.args.args) == 1
          assert node.args.args[0].arg == 'intervals'
          assert not node.args.defaults and not node.args.kwonlyargs
          assert not node.args.vararg and not node.args.kwarg
          assert not node.args.kw_defaults
          assert all(not isinstance(x, (ast.Import, ast.ImportFrom,
                     ast.Global, ast.Nonlocal, ast.AsyncFunctionDef))
                     for x in ast.walk(tree))
          PY
"""
WORKFLOW_SHA256 = hashlib.sha256(SAFE_WORKFLOW.encode()).hexdigest()
_HEX40 = re.compile(r'[0-9a-f]{40}\Z')
_HEX64 = re.compile(r'[0-9a-f]{64}\Z')


def check_baseline(record):
    """Validate trusted, API-observed baseline facts; do not install anything."""
    if (type(record) is not dict or set(record) != {
            'repository', 'repository_id', 'visibility', 'archived',
            'base', 'base_sha', 'readme_present', 'smoke_workflow_present',
            'intervals_workflow_present', 'intervals_source_present',
            'smoke_workflow_blob', 'intervals_workflow_blob'}
            or record['repository'] != REPOSITORY
            or type(record['repository_id']) is not int or record['repository_id'] != REPOSITORY_ID
            or record['visibility'] != 'private' or record['archived'] is not False
            or record['base'] != BASE_BRANCH or record['base_sha'] != BASELINE_SHA
            or record['readme_present'] is not True
            or record['smoke_workflow_present'] is not True
            or record['intervals_workflow_present'] is not True
            or record['smoke_workflow_blob'] != SMOKE_WORKFLOW_BLOB
            or record['intervals_workflow_blob'] != INTERVALS_WORKFLOW_BLOB
            or record['intervals_source_present'] is not False):
        raise ValueError('INTERVALS_BASELINE_NOT_APPROVED')
    return True


def check_head(record, *, task_id, expected_head, source_sha256):
    """CI evidence must match a single, prior reviewed candidate and PR head.

    A true result is NOT an authorization to write, merge, or mark E2E done.
    """
    if (type(record) is not dict or set(record) != {
            'repository', 'repository_id', 'base', 'base_sha', 'branch', 'draft',
            'head', 'path', 'source_sha256', 'workflow_path',
            'workflow_sha256', 'ci_head', 'ci_run_attempt', 'ci_status',
            'pr_number', 'changed_files', 'test_kind'}
            or type(task_id) is not str or not re.fullmatch('[0-9a-f]{32}', task_id)
            or type(expected_head) is not str or not _HEX40.fullmatch(expected_head)
            or type(source_sha256) is not str or not _HEX64.fullmatch(source_sha256)
            or record['repository'] != REPOSITORY
            or type(record['repository_id']) is not int or record['repository_id'] != REPOSITORY_ID
            or record['base'] != BASE_BRANCH or record['base_sha'] != BASELINE_SHA
            or record['branch'] != 'feature/jotasks-intervals-' + task_id
            or record['draft'] is not True
            or record['head'] != expected_head
            or record['path'] != SOURCE_PATH or record['source_sha256'] != source_sha256
            or record['workflow_path'] != WORKFLOW_PATH
            or record['workflow_sha256'] != WORKFLOW_SHA256
            or record['ci_head'] != expected_head
            or type(record['ci_run_attempt']) is not int or record['ci_run_attempt'] != 1
            or record['ci_status'] != 'success'
            or type(record['pr_number']) is not int or record['pr_number'] < 1
            or record['changed_files'] != ['A:intervals.py']
            or record['test_kind'] != 'static_only'):
        raise ValueError('INTERVALS_HEAD_CI_UNVERIFIED')
    return True
