<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Synthetic optical source and stress benchmark

This is the original VisionLab optical-region benchmark and optional multi-region
response diagnostic, separated from the live fixture locator. It uses no camera,
DMX or network, and neither its regions nor its synthetic labels can establish
physical fixture identity or authorize learning, control or output.

The generator creates eight reproducible scenes (single source, reflection,
two independent sources, two plus reflection, overlapping sources, a small
aperture, exposure-only and a hot-pixel control), each with OFF, control,
A-only, B-only and simultaneous probes. This is a known synthetic oracle, not
an identification of real devices. The benchmark distinguishes missed and
false optical regions, false controls, count mismatches and ambiguous
co-responses, rather than equating visible regions to physical fixtures.

The stress runner applies a reproducible eight-case perturbation set: clean,
three independent noise strengths, dimmed output, dimmed plus noise, gradient,
and one-pixel jitter. The optional noise-supported locator corroborates
components with a second signed-difference analysis, without changing the
existing production single-fixture locator. Paired replicates report baseline
and candidate counts, including new misses and false regions. A synthetic
score is not calibrated field accuracy or a deployment decision.

## Run locally

From the public repository, use the existing offline NumPy/OpenCV requirements
(Python 3.11+). For example, on a POSIX host:

```sh
python -m pip install -r JoLight/requirements-camera-opencv.txt
out=$(mktemp -d)
python -m JoLight.optical.synthetic_optical_sources \
  --output "$out/dataset" --source-commit "$(git rev-parse HEAD)"
python -m JoLight.optical.optical_stress_benchmark \
  --dataset "$out/dataset" --output "$out/stress" --replicates 2
```

The generator uses a new directory outside the source tree, creates 40 local
PNGs, a manifest and a baseline report. The evaluation APIs are read-only;
the stress CLI writes only to a new separate output directory. Neither dataset
nor report belongs in a public commit. The input loader validates the manifest,
all checksums, canonical scene/state paths, bounded PNG dimensions and exact
re-generated image pixels and oracle labels. A hash plus a claim of synthetic
provenance is not sufficient. The recorded commit is supplied by the caller;
it is not an authenticated measurement provenance certificate.

Run the synthetic suite with `python -m unittest discover -s tests -p 'test_*optical*.py'`.
The report is intentionally not an automatic fixture recognition or promotion
gate. Compare independently labeled real captures separately before any field
acceptance or live-system change.
