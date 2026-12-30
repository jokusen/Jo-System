<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Existing Work pilot preview and diagnostic observation (V1)

This is the read-only selection and diagnostic portion of the original
installed `jocontrol_work_pilot.py` and its original issue-preview tests,
adapted to the existing public proposal validator and supplied repository
pins. Original SHA-256 values:
- `jocontrol_work_pilot.py`: `3962a6477de53319eb1fe825e88cbf947a7554c66e6d36942128e882fc7dd2ff`
- `test_work_issue_preview.py`: `08a8c90a024633f29d9de1d001b70f1fceec340b73c558407b4e69ade39098c1`

Only the historical fixed test-only V1 proposal shape is interpreted here.
The current repository-aware V2 binding remains in
[`project_work_binding.py`](project_work_binding.py); this does not replace
it or create any new operational path.

- `issue_preview` prioritizes eligible proposals by descending priority,
  then ascending issue number; dependencies must be known complete and
  already registered issues are excluded. Ordinary issue text is not a
  proposal. The existing software change contract validates its scope.
- `draft_hint` finds a single conventional owner/repository-bound draft,
  rather than reusing ambiguous, stale or previously bound drafts.
- `event_observation` distinguishes an observed claim, conflicting claim,
  changed work head, open trigger without confirmed receipt, and no open
  trigger. None demonstrates that Work started, failed, or completed.
- `observation_summary` retains only bounded observation codes and numeric
  evidence bound to the supplied preparation and project pins.
- `parse_abort_report` recognizes the original fixed typed abort marker
  only for a matching, unedited owner comment on one exact trigger,
  within the relevant time and claim phase. Even a comment labeled
  `NATIVE_RUN_READBACK` remains an advisory comment, not native attestation.

The caller supplies independently authenticated **complete** snapshots,
trusted `WorkPins` (repository name, numeric repository/owner identity,
owner login, target branch), and, where required, previously established
registered/completed issue sets. The boolean `complete` is a caller
assertion; the functions cannot prove completeness, authentication,
freshness, prior completion, isolation or a real Work run. The portable
preview digest is not a production scope digest, approval or signed grant.
No private repository identifiers or actual issues, comments, logs,
credentials or queue data from the original workspace are included.

This module performs no I/O, network calls, database writes,
PR creation, provider dispatch, restart, retry, or authorization. The
existing owner remains authoritative. Tests use synthetic inputs only.

```sh
python -m unittest discover -s tests -p test_current_work_pilot_observation.py -v
```
