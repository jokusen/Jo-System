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

## Local journal handoff

The public `pv_journal.run_journal_tick` derives the daily JSONL writer and
persistent cleanup marker from the original read-only service. It calls the
same `pv_runner.run_tick` and does not add another acquisition queue or timer.
A local operator supplies a stable mode-0700 state directory and existing
trusted authorization, health and read-only capture callbacks. The current
host's authenticated adapter, device configuration, service installation and
approval binding are deliberately not included. Running the module itself
starts nothing. It does not import provider-specific libraries.

The writer validates the exact measurement schema, uses the UTC date as the
journal name and appends privately with mode 0600. It rejects symlinks,
hardlinks, non-regular files, partial trailing records and non-increasing
same-day timestamps. It synchronizes the file and directory. `pv_log.summarize`
can read the resulting records, preserving measured zero versus missing.
A lower-level `publish` helper is for the already-admitted single writer, not a
second concurrent writer.

A durable `cleanup.pending` marker is created before the read, inside the
existing acquisition slot. If a capture, cleanup, postcheck, cancellation or
write does not produce a verified durably persisted result, the marker stays
and further ticks are denied. A successful durable sample clears it. An
operator must verify the previous acquisition and cleanup before resolving a
remaining marker; do not remove it automatically or blindly retry. This is
not a live-device or automatic recovery acceptance test.

The existing host scheduler, not this library, owns the single read interval.
The original systemd timer schedules after completion, with at least 15 minutes
between runs. No units are installed, enabled or modified here. Any operational
adapter and schedule must be verified separately.

## Firmware-change resilience (offline candidate)

Each transport exception now carries a fixed, non-sensitive failure stage
(manager, proxy, discovery, backend, client, connect, nonce, login or read).
Unknown exceptions, authorization failures, PIN/registration requirements and
unknown replies still stop. No secret, raw packet or exception text is emitted.

The optional trusted `confirm_transient` and `verify_proxy_slots` callbacks jointly enable one narrowly defined
recovery case: a typed connection/timeout exception during connect, nonce
extraction or authenticated read; the original link must already be down
before local cleanup. The trusted adapter must explicitly confirm that evidence;
a disconnected client alone is insufficient because the provider might have
disconnected it internally. A read also requires the existing matching link-loss
classification, not an unexplained or invalid reply. A fresh authenticated
proxy slot snapshot after GATT cleanup must show all slots free and no allocated
slots. Proxy and manager cleanup and the existing postcheck must all succeed.
The supplied `audit_proxy_slots` helper only subscribes to the slot snapshot
on the existing authenticated proxy API; it does not initiate a BLE operation.
Without both callbacks or complete evidence, the old stop behavior remains.
The admitted tick writes a **null gap** durably, then the existing journal
clears its own marker. The next ordinary scheduler slot may read again;
there is no immediate retry or extra radio session. A pre-existing crash hold
is never cleared automatically by this code.

Firmware-update research: the upstream hiflow-ble documentation describes
encRand rotation after updates and the read-only app-information-data request.
Keep the stable device identity, freshly obtain the session nonce, and treat
firmware/version and registration as separate evidence. Firmware metadata
acquisition requires its own verified adapter/approval; this change adds no
extra device request. No supported inverter OTA transport has been established
for the exact HMS-800-2WB. The manufacturer manual, section 5.4.4 (Europe
REV 1.1 202510), describes the supported update via S-Miles Home, not an
ESP-proxy API. Do not send guessed upgrade commands, replace grid
settings, or install unofficial firmware. ESP32-C3 OTA is a separate capability:
verify the existing partition layout, authenticated signed image, first-boot
health and rollback path before a real update; no flash in this package.

References:
- https://github.com/TheTiEr/hiflow-ble
- https://www.hoymiles.com/uploadfile/1/202510/bdf425f687.pdf (section 5.4.4)
- https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-reference/system/ota.html

The public source and synthetic tests are not a live installation or device
acceptance. The host adapter must be separately reviewed and bound to its
approved configuration before activating the optional recovery behavior.
