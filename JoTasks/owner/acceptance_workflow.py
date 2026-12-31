"""Exact non-secret workflow permitted in the disposable acceptance baseline."""
PATH = '.github/workflows/smoke.yml'
NAME = 'JoTasks software acceptance'
CONTENT = '''name: JoTasks software acceptance
on: [pull_request]
permissions:
  contents: read
jobs:
  smoke:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - run: python -c "import smoke; assert smoke.answer() == 42"
'''

HOSTED = 'hosted-v1'
ISOLATED = 'isolated-jo-operator-v1'
REPOSITORY = 'jo-reference-owner/jotasks-reference-smoke'
REPOSITORY_ID = 990000000007
RUNNER_LABEL = 'jtci-990000000007-20261023'
ISOLATED_CONTENT = '''name: JoTasks software acceptance
on: [pull_request]
permissions:
  contents: read
jobs:
  smoke:
    if: github.repository == 'jo-reference-owner/jotasks-reference-smoke' && github.event.pull_request.head.repo.full_name == github.repository && github.event.pull_request.base.ref == 'main'
    runs-on: [self-hosted, jtci-990000000007-20261023]
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          persist-credentials: false
      - name: Verify exact PR head and harmless change
        env:
          EXPECTED_HEAD: ${{ github.event.pull_request.head.sha }}
        run: python3 -c "import os, subprocess, smoke; assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == os.environ['EXPECTED_HEAD']; assert smoke.answer() == 42"
'''


MANAGED = 'isolated-jo-operator-managed-v1'
MANAGED_LABEL = 'jtci-990000000007-repeatable-v1'
MANAGED_CONTENT = ISOLATED_CONTENT.replace("base.ref == 'main'", "base.ref == 'ci-repeatable-v1'").replace(RUNNER_LABEL, MANAGED_LABEL)


def content(profile=HOSTED):
    if type(profile) is not str or profile not in (HOSTED, ISOLATED, MANAGED):
        raise ValueError('UNTRUSTED_RUNNER_PROFILE')
    return MANAGED_CONTENT if profile == MANAGED else ISOLATED_CONTENT if profile == ISOLATED else CONTENT


def validate(profile, repository, runner_id):
    content(profile)
    if profile in (ISOLATED, MANAGED):
        if (repository != REPOSITORY or type(runner_id) is not int or runner_id < 1):
            raise ValueError('UNTRUSTED_RUNNER_BINDING')
    elif runner_id is not None:
        raise ValueError('UNTRUSTED_RUNNER_BINDING')
