<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Passive host diagnostics

This package contains the original independent JoTasks host, kernel and
resource observation contracts, adapted to the public JoControl observation
schema. It is not a host attestation issuer, scheduler, service installer or
execution grant. No second queue or mandatory approval gate is added.

## Use

On Linux, explicitly request a passive local summary as an ordinary
unprivileged user from the repository root:

```sh
python3 -m JoTasks.project_passive_health --local
```

The command returns JSON aggregate status and reasons. Missing/unavailable
sources are not treated as healthy; unavailable or stale collection exits 2.
It never calls smartctl, scans disks, reads device nodes, starts services,
writes a receipt or exports logs. The default local archive observation is
unknown: existing private queue paths and job IDs are intentionally absent.
An existing authorized owner may supply independently obtained generic
archive role rows to `host_resource_reader.read_observation` (reserve,
archive, copies; name, state, last-start, last-finish). This is only
information, never proof of raw recovery inactivity.

When present, the protected local manifest has schema
`jotasks-passive-smart-local-v1`, a SHA-256 digest of the independently
reviewed smartd configuration, and exactly three roles (system, usb, sata).
The reader only accepts root-owned protected cache files matching the
manifest. Real device paths, configuration, filenames and records are
installation-specific and are not distributed. Missing or changed evidence
is explicitly reported as unknown. Do not construct a production manifest
from synthetic fixture values.

The separate `ops/host-monitor` Python source and systemd unit are reviewable
reference artifacts. The unit requires privilege to observe the Linux
kernel ring; publishing it does not install or activate it. Do not execute
a privileged interpreter from a user-writable source checkout. A separate
reviewed local deployment would need to verify exact file digests, permissions,
systemd isolation and observability first. The reader pins these published
artifact bytes and rejects mismatched installed copies. The kernel monitor
matches bounded finite windows against journal entries, latches errors and
reports only counters; it does not preserve message bodies. A matched
window is not a guarantee of system stability or continuous capture.

## Tests

```sh
python3 -m unittest discover -s tests -p 'test_kernel*.py'
python3 -m unittest discover -s tests -p 'test_project_host*.py'
python3 -m unittest discover -s tests -p 'test_project_passive_health.py'
python3 -m unittest discover -s tests -p 'test_project_resource_gate.py'
python3 -m unittest discover -s tests -p 'test_host_resource_reader.py'
python3 -m unittest discover -s tests -p 'test_routine_policy_model.py'
```

These fixtures exercise the actual parsing, file custody, finite-window
matching and read-only boundaries without hardware access, live SMART queries,
privileged writes or owner activation. The original owner-daemon queue tests
and private UI integration test depend on the separate development owner and
are not ported as a second implementation. The public resource and routine
policy functions are isolated classifiers and do not authorize actions.
Actual installed-service operation is a separate acceptance step.

## License

New own code, tests and service reference in this package are EUPL-1.2.
This documentation is CC-BY-SA-4.0. Existing imported public JoControl and
JoTasks dependencies retain their prior licensing.
