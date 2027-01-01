# JoCam – original camera-mount development and offline calibration

This package preserves the existing JoCam mechanical development from V0.1 to
V0.9 and the original November offline checkerboard tool. It is not a new mount
design, not a complete camera firmware release and not a production calibration.

## Mechanical source history

| Revision | Original design / purpose |
| --- | --- |
| [V0.1](cad/v0.1) | Multi-camera holder concept; upper adapter not yet matched to genuine Seeed shell |
| [V0.2](cad/v0.2) | Four fixed mounting positions, 102/142 mm nominal shell-center spacing |
| [V0.3](cad/v0.3) | Three connector clearance coupons A/B/C |
| [V0.4](cad/v0.4) | B connector incorporated into base and camera adapter |
| [V0.5](cad/v0.5) | Corrected outside face of camera shell |
| [V0.6](cad/v0.6) | Corrected front orientation |
| [V0.7](cad/v0.7) | Reversed dovetail: female groove in camera and male keys on base |
| [V0.8](cad/v0.8) | +0.10, +0.20, +0.30 mm test coupons |
| [V0.9](cad/v0.9) | +0.30 mm selected after a physical small-coupon fit test; unchanged V0.7 camera shell |

All nine SCAD files are original and byte-identical to their saved design sources.
The V0.9 small coupon was reported to fit and release with modest hand force.
That does **not** establish the fit of a complete printed base or an optical
baseline. These are historical tabletop prototypes, not load-rated mounts.
**No overhead, inverted, or use above people:** the sliding connection has no
positive lock. Check the fitting, PCB, cables and retention on the bench; do
not force a tight connection. The V0.1–0.8 designs are historical, not preferred
current print candidates.

### Reproduce a part with OpenSCAD

Run from the repository root, choose a new output file outside the source tree,
and use the part names in each SCAD source. For example, render V0.9 base and
small coupon (independent of the original third-party shell):

```sh
openscad -D 'part="base"' -o /tmp/jocam-v09-base.stl JoCam/cad/v0.9/JoCam_v09_Reverse_Bplus030.scad
openscad -D 'part="fit_male_small"' -o /tmp/jocam-v09-coupon.stl JoCam/cad/v0.9/JoCam_v09_Reverse_Bplus030.scad
```

For camera shell and assembly parts in V0.2/V0.4–V0.9, obtain the original
**Grove Vision AI V2 Enclosure – Bottom – v7** STL from
[Seeedstudio's original design](https://www.thingiverse.com/thing:6989378),
and put a local copy in the `original/` subdirectory alongside the selected
SCAD file, with the exact name
`Grove_Vision_AI_V2_Enclosure_-_Bottom_-_v7.stl`. Before rendering, check the
expected SHA-256 from [the source manifest](SOURCE_MANIFEST.json). A missing or
different shell is not compatible evidence. The external shell, its derived
meshes, and third-party preview libraries are **not distributed here**. Preserve
Seeedstudio attribution and its original CC BY-SA license when distributing
derivatives. The original source itself specifies the license of the original
JoCam geometry; V0.7–V0.9 mixed sources explicitly use CC BY-SA 4.0. No third-party
firmware, private images or G-code are included.

[CAD verification](CAD_VERIFICATION.json): OpenSCAD 2021.01 freshly rendered
36 printable part variants from the original sources using the verified local
dependency. The recorded closed-mesh, winding, connected-body, bounding-extent
and volume checks compare each against its archived reference STL. They do not
prove exact surface equality, mechanical strength, optical geometry or fit.
The V0.9 camera and +0.30 coupon references are byte-identical to the V0.7
camera and V0.8 +0.30 coupon, respectively.

## Offline checkerboard preparation

[Original A4 target, page 1](calibration/target-A4-page-1.pdf) has 7 x 10
25 mm squares (6 x 9 inner corners) and a 100 mm printed check line. Print
at 100%, measure the check line and keep the board flat. The archived second
page included site-specific details and is not distributed. The actual
optical baseline is not the CAD shell-center spacing. Keep the board still
during each sequential pair; vary angle, distance and board position across
pairs. Do not equate a numerical fit with hardware synchronization.

Use the existing saved `jocam-stock-evaluation-v2` JSON and its neighboring
JPEGs, from a trusted local folder. Images and reports remain private.
Specify distinct, independently known camera roles; no installed device IDs
are assumed. The tool does not open cameras, discover devices, send light
commands or update runtime calibration.

```sh
python3 -m pip install -r JoLight/requirements-camera-opencv.txt
python3 -m JoCam.calibration.checker --self-test
python3 -m JoCam.calibration.checker --report /path/to/jocam-report.json \
  --left-id YOUR_LEFT_ID --right-id YOUR_RIGHT_ID \
  --output /path/to/new-provisional-result.json
```

The report must contain `pairs` with `pair_success: true`, `frames` of
`role`, `device_id`, and local image basename `file`. Matching roles are
`kicam_left` and `kicam_right`. The original finder uses both OpenCV detector
variants, rejects missing/small patterns and changed resolutions, and only
attempts calibration after at least 12 accepted pairs by default. The port
requires explicit identities, rejects malformed/duplicate frame roles, reused
decoded image data and unbounded/non-JPEG files, and creates the output only
if it does not exist. When supplied, the capture report's SHA-256, width
and height must match the exact JPEG bytes being decoded; any contradiction
rejects the pair as `capture_metadata_mismatch`. Legacy reports with
missing metadata can still be assessed, but missing checksums are not
evidence of capture integrity. A pair is also rejected as
`repeated_checkerboard_pose` when either camera's 54 detected corners all
lie within one pixel of that camera's earlier accepted pose (including
reversed corner order). Changes in brightness or encoding alone cannot
add new geometry. Move and tilt the board between pairs; keep it still
during each pair. The duplicate filter does not establish sufficient
pose diversity: independently verify the capture procedure and real geometry. The output is always provisional,
even if the numerical quality gate passes. No live hardware test was made.

License: original CAD sources retain their stated licenses and Seeed
attribution; checker code MIT; own accompanying documentation and target
page CC BY 4.0 (Jo-System / jokusen). See [repository licensing](../LICENSE.md).

## Produce the local Stock evaluation for the checker

The original JoCam stock evaluation's alternating left/right capture and report
writer are available as `JoLight.jocam_evaluation`, adapted to the existing public
finite SSCMA transport. The local operator, not the software, selects both known
serial ports and stable IDs. Do not select devices already owned by another
process. Run only on a bench, with the intended scene and explicit permission
to capture and store images. No automatic discovery, camera settings or reset,
light output, uploads, or background recording. The example is an operator
command, not a required step of the public offline tests.

```sh
python3 -m pip install -r JoLight/requirements-camera-serial.txt
python3 -m JoLight.jocam_evaluation --capture \
  --left-port /dev/ttyACM0 --right-port /dev/ttyACM1 \
  --left-id YOUR_LEFT_ID --right-id YOUR_RIGHT_ID \
  --pairs 20 --output /path/to/private/new-evaluation
```

Replace the example ports with the actual stable local serial paths (Windows:
`COMn`). Keep the output directory inside a trusted private parent, outside
the repository. The command creates a new directory and will not overwrite
existing images or reports. It verifies both identities before capture; the
existing adapter brackets each image read with identity checks and bounds each
transaction. The successive INVOKEs are intentionally serialized, alternating
L/R and R/L to match the original evaluation logic. The public finite adapter
retires a failed transaction; the writer does **not** retry a retired session
or reopen a camera automatically. If a pair cannot be completed, already saved
images and complete pairs are listed in a separately named
`jocam-partial.json` (distinct `jocam-stock-incomplete-v1` schema, exit 2).
This is not a successful evaluation or a calibration input. A storage failure
or external interruption can leave private images without a report; absence
of a complete report must never be treated as success.

A complete run produces `jocam-report.json` in the original stock evaluation
schema. It includes local JPEGs, their SHA-256, frame IDs/roles, timings, boxes,
performance metadata and the actual successful INVOKE count for the complete
run. The older compatibility field `hardware_action: NONE` refers to no
fixture/lighting actuation, **not** to the absence of camera capture.
Use the existing diagnostic reader to validate the completed host records:

```sh
python3 -m JoLight.jocam_pairing evaluation /path/to/private/new-evaluation/jocam-report.json
```

The same JSON and images can then be passed to the offline calibration checker
above. Camera-reported IDs and host timestamps are not authenticated physical
identities or sensor synchronization. The original source also included
automatic discovery, a recovery loop and extra independent snapshot requests;
these are not duplicated by this explicit, bounded public capture workflow.
Tests exercise the actual stock adapter with simulated serial responses and
the real JPEG checker with synthetic images; no actual cameras were operated.

### Historische CalCam-Aufnahmen und Dual-Kamera-Gehäuse

Die [Originalquellen der CalCam-Mechanik](calcam-cad/README.md) umfassen sieben OpenSCAD-Revisionen, zwei modulare JCI-1-CadQuery-Generatoren und deren fünf ursprüngliche Eingabemeshe. 59 frische Geometrieexporte wurden mit den archivierten Entwürfen verglichen; keine Last- oder physische Montagefreigabe.

### Historischer CalBox-Messaufbau

[Original-Baupläne V1.0/V1.1/V2.0, Markervorlage und Halterentwurf](calbox/README.md).
V2-Marker und idealisierte Sichtgeometrie erneut geprüft; ältere Markergröße
fehlerhaft, STL besteht aus fünf separaten Schalen. Keine reale Mess- oder
Baufreigabe.
