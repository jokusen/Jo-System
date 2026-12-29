<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Read-only PV capture components

The original JoEnergy read-only capture core is separated into the public
`pv_runner`, `pv_slot`, `pv_tick` and `pv_transport` modules. It is intended
for the existing local inverter integration, not a second service. The
operational host configuration, authentication material, device identifiers,
transport packages, service activation and private measurement logs are not
included. No installed system is changed by this source release.

## Integration contract

- `pv_runner.run_tick` receives the existing trusted local authorization and
  health callbacks, a private state directory (mode 0700), the current boot
  identity, and caller-supplied read and sink callbacks. It admits at most
  one acquisition per persistent 15-minute interval. An unfinished
  reservation also accounts for the session timeout.
- `pv_transport.acquire` receives the existing independently configured
  manager, proxy, client and read-only session factories plus explicit target
  and backend validation. It does not import provider-specific libraries,
  discover arbitrary targets, set clocks, send power commands or schedule
  automatic retries. The adapter must supply authenticated read-only
  operations; do not treat dependency injection as authorization. Cleanup is
  checked before a captured sample is accepted.
- `pv_tick.capture_once` rechecks authorization/health after the read.
  It accepts a single validated AC reading, including **measured 0 W**, or
  explicitly known unavailable results as **null**. Unknown or invalid
  replies and unverified cleanup are denied instead of being fabricated as
  zero.
- Accepted records use the existing `joenergy.pv-ac/v1` schema. The caller
  owns an independently configured sink; the capture modules do not write
  production logs. Existing `pv_log` and `pv_ac` can interpret the records.

The public core is usable with injected adapters on Python 3.11+.
The persistent POSIX admission file uses exclusive locking and protected
state, and refuses unsupported platforms. Existing native transport,
service installation, host identity and actual hardware acceptance remain
separate. No new hardware run or service activation is part of this package.

## Offline tests

```sh
python3 -m unittest discover -s tests -p 'test_pv*.py'
```

All transport objects in the fixtures are synthetic. Tests exercise persistent
cooldown, wrong/missing targets, revocation, unverified cleanup,
malformed replies, and the difference between measured zero and unavailable
data through the existing public reporting interface.

New own sources and tests: EUPL-1.2. This guide: CC-BY-SA-4.0.
Existing public reporting dependencies retain their original licenses.
