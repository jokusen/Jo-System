# JoLight CalCam v0.1 API contract

Protocol version: `jolight-calcam-v1`

This legacy bench protocol has no authentication or transport encryption. Restrict it to a controlled, isolated test network with non-sensitive images and disposable lab credentials; do not expose endpoints to the Internet or untrusted clients.

## Discovery

UDP port: `38741`

Request payload:

`JOLIGHT_CALCAM_DISCOVER_V1`

Reply: one UTF-8 JSON datagram containing at least `protocol`, `name`, `model`, `fw` and `ip`.

## GET /api/v1/status

Must return JSON with at least:

- `protocol`
- `name`
- `model`
- `fw`
- `sensor_pid`
- `sensor_name`
- `mode` (`preview` or `research`)
- `width`
- `height`
- `jpeg_quality`
- `stream_port`
- `aec`
- `agc`
- `awb`
- `awb_gain`
- `aec_value` and compatibility alias `exposure`
- `agc_gain` and compatibility alias `gain`
- `uptime_ms`
- `wifi_rssi`
- `free_heap`
- `free_psram`
- `frames_captured`
- `capture_failures`
- `camera_recoveries`
- `wifi_reconnects`
- `reset_reason`

The exposure/gain alias pairs must reflect the same actual sensor state. Width/height and mode must be derived from the effective sensor framesize, not merely the last requested mode. `sensor_name` may currently report `OV2640`, `OV3660` or `OV5640`; v0.1 must not automatically change focus behavior.

Useful diagnostics include `camera_initialized`, `camera_ready`,
`fresh_lock_required`, `controls_locked`, `frames_dropped`, `stale_frames_discarded`, `last_camera_error`,
`setup_ap` and `nvs_ready`. After recovery, initialized sensor identity and
effective controls remain visible while `camera_ready=false` and
`fresh_lock_required=true` prevent capture until a new successful LOCK.

## GET /api/v1/control

Query parameters: `var` and `val`.

Required controls and conservative v0.1 domains:

- `mode=preview|research`
- `framesize=VGA|SVGA`
- `quality=0..63`
- `aec=0|1`
- `agc=0|1`
- `awb=0|1`
- `aec_value=0..1200` or compatibility alias `exposure=0..1200`
- `agc_gain=0..30` or compatibility alias `gain=0..30`

The manual exposure/gain ranges deliberately use the common conservative status/API domain supported by the v0.1 camera family; a sensor may support a wider internal range, but v0.1 does not expose it automatically.

Numeric input is parsed strictly. Boolean controls accept only the integers `0` and `1`. Malformed, overflowing, unknown or out-of-range values are rejected before a sensor setter is called. After a valid numeric setter call the effective sensor status must equal the requested value; a silently wrapped or clamped value is treated as a failed request rather than false success. A failed mode/framesize request must not mutate the reported mode. Successful numeric responses report the effective sensor value as JSON number in `value` and include the effective exposure/gain aliases.

## POST /api/v1/calbox/auto

Enable AEC, AGC, white balance and AWB gain and report the effective states truthfully. Exposure/gain aliases are included in the response.

## POST /api/v1/calbox/lock

Freeze measurement conditions after auto-settle by disabling AEC, AGC, white
balance and AWB gain, then return the sensor driver's resulting state. Cached
manual exposure/gain fields are never written back during this transition
because they are not a truthful readback of the live auto-selected registers
on every supported sensor. Do not report success while an automatic remains
active. Any failed or partially applied AUTO or LOCK transition invalidates measurement readiness until a fresh successful LOCK, even if cached controls appear unchanged.

## GET /capture.jpg

Return exactly one finite JPEG image with a valid JPEG content type. Capture uses a bounded camera lock, compares the pinned camera driver’s monotonic frame-start timestamp to the current acquisition request, discards a queued older frame and never returns stale measurement images. Intentional freshness discards increment `stale_frames_discarded` rather than the error counter `frames_dropped`. The bounded two-attempt capture fails rather than returning an older exposure. It copies the JPEG into independent PSRAM send storage, and returns the camera framebuffer before releasing the lock and beginning potentially blocking network transmission.

## Dedicated MJPEG stream

Preferred port: `81`; endpoint `GET /stream`. Status advertises the port through
`stream_port`. If that optional server cannot start, `stream_port=80`
truthfully advertises finite `GET /capture.jpg` snapshots as the fallback (not
an MJPEG endpoint). Streaming uses a separate, lower-priority HTTP task pinned
away from the control task. The control server admits seven sockets and the
acceptance workload uses at most six concurrent clients, without LRU-evicting
active requests. The OV3660-safe camera path retains one PSRAM framebuffer
with `CAMERA_GRAB_WHEN_EMPTY`; each JPEG is copied into independent PSRAM send
storage and the camera framebuffer is returned before any network send.
Socket waits, camera locking, and frame pacing are bounded so a slow or aborted
stream cannot monopolize the control/snapshot server.

## Provisioning

Wi-Fi credentials are local device configuration only. If no usable stored credentials are present, a temporary setup AP may be exposed.

`POST /api/v1/wifi` accepts bounded `application/x-www-form-urlencoded` style fields `ssid` and `password`. The complete declared request body must be read using bounded timeout retries; percent encoding and `+` form semantics are decoded before validation. Truncated `%xx` escapes, malformed encoding, truncated bodies and overflowing data fail closed and must not overwrite valid credentials. Password material must never be logged.

Persistent provisioning is allowed only while NVS initialized successfully. NVS initialization failures must not trigger automatic partition erasure; the device remains diagnosable and can use fallback networking, while persistent writes fail clearly. Every successfully opened NVS handle is closed on both success and error paths.

## Recovery and safety

Camera initialization, camera recovery and Wi-Fi recovery loops are bounded. A
camera that recovers after a locked measurement state is explicitly unavailable
for capture until a fresh LOCK succeeds; the old measurement state never
silently resumes. Camera status/control access must not race camera
deinitialization/recovery, and diagnostic counters plus the associated error
string are snapshotted under the same lock. Resolution changes discard queued
and transition frames before the new mode is published; any failed resolution setter or post-change flush reinitializes to the last accepted resolution (even if the driver restored only cached size). Failed recovery invalidates readiness. On station
disconnect, connected state and stale station IP are cleared before bounded
reconnect attempts, followed by a local setup-AP fallback if that budget is
exhausted.

CalCam v0.1 must not write eFuses, enable Secure Boot/Flash Encryption or perform other irreversible security-state changes. Flashing remains a deliberate bench/release action and is not performed by the runtime API.
