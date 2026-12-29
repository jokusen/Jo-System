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
if it does not exist. Repeated but differently encoded images and insufficient
pose diversity can still invalidate a numerical fit: independently verify the
capture procedure and real geometry. The output is always provisional,
even if the numerical quality gate passes. No live hardware test was made.

License: original CAD sources retain their stated licenses and Seeed
attribution; checker code MIT; own accompanying documentation and target
page CC BY 4.0 (Jo-System / jokusen). See [repository licensing](../LICENSE.md).
