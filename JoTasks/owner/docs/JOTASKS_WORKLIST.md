# Protected cross-project worklists

This section documents the original source-only worklist contract in the public reference owner. It does not configure a real provider, repository, operator session or production installation.

## JoData pagination source guards and prioritized worklists

The new, distinct JoData source grant covers only `duplicate_next_page` input
validation in `jodata/duplicate_pages.py`: strict integer progress (not bool),
valid phase and integer limit 1..240. Its AST check permits only the known
additive rejection checks, never cursor/completion changes, other functions,
imports, runtime, database, deletion, or installation. Previously accepted
checks must remain present. One new ordinary synthetic regression-test file is
required; all existing tests stay unchanged. Both pre-publication and exact
merge validation use the original base. The read-only AGENTS.md automatically
included in the source context is not treated as an edited path. Existing
source correction and source-only CI repair rules apply without broader scope.

An authenticated automatic order can explicitly begin with `Arbeitsliste:`
followed by one distinct supported JoData or JoDiag objective per line, within
the existing input limit. Version 3 of the existing order grant stores each
exact objective, project and action. The existing owner advances atomically
only after the preceding protected merge and confirmed main CI. Prior receipts
include repository identity; returning to a repository requires its last
confirmed merged SHA. All objectives must fit supported protected scopes;
unsupported lines reject the entire submission. Older grants and draft-only
proposals are not upgraded. No second queue, background Drive polling, arbitrary
project authority or automatic adoption of old PRs.

Optional `project-worklist.json` in the private owner configuration is a small
read-only prepared snapshot of the priority plan, not an authorization. The
operator sees the exact objectives and starts the list through the existing
authenticated HTTPS form. A stable snapshot request ID makes repeated clicks
idempotent. Local owner-only regular file, strict schema, bounded size, no
symlinks, no new credentials; unsupported snapshots are not shown. Import of
fresh snapshots is explicit, not a live synchronization of the whole Drive
plan. No private document text or links need be published.

Synthetic example (not an execution request):

```text
Arbeitsliste:
JoData: Korrigiere in duplicate_next_page ungültige boolesche und Fließkomma-Fortschrittswerte mit ValueError und Regressionstests.
JoDiag: Korrigiere in telemetry.layout Zeitachsen ohne darstellbare Breite. Ergänze Regressionstests.
```

The local reference profile contains example repository bindings only. The real private operator configuration and a prior live release are not used by tests. A successful public source build or test does not confirm installation, provider availability or any live merge. Source: original section of `docs/PROTECTED_PROJECT_INTEGRATION.md` at `ccd1a612`; historical operating evidence and private snapshots not included. Documentation: CC BY-SA 4.0.
