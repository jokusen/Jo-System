# Causal acoustic context and advisory palette memory

Original experimental JoLight acoustic context modules (December 12–13, 2026),
with original synthetic tests and verified source hashes in
`ORIGINAL_SOURCES.json`. This is a standalone NumPy-only analysis package,
not a replacement for the existing runtime or the later rhythm models.

- `AcousticContext(rate)`: half-second mono PCM window, quarter-second
  hop, 12 bounded acoustic prototypes; candidate changes and recurrences.
- `MotifContext(rate)`: compares four-second descriptor sequences against
  bounded history; similarity is advisory, not a confirmed musical phrase.
- `TextureContext(rate)`: estimates spectral/progression/modulation changes.
- `ArrangementContext(rate)` and `Gate(threshold)`: combine evidence for
  candidate boundaries. Gate confirms two consecutive observations.
- `PaletteMemory`: session-local advisory historical palette suggestion,
  requiring explicit current eligibility, valid generation, stable referenced
  palette and a fresh observation. It never switches a palette or authorizes output.

Use 16000, 22050, 44100 or 48000 samples/s. Supply normalized real mono
PCM in [-1, 1] and the caller's finite end-of-block clock in seconds. Acoustic
and motif observers accept up to a quarter second per call; texture and
arrangement observers require exact 20 ms blocks. A malformed sample or clock
resets the observer; time discontinuities reset history. Acoustic/motif event
times refer to observed windows (a consumer must not act before receipt);
texture/arrangement observations are marked at availability. Each observer
owns a separate bounded state; do not run them in parallel solely to duplicate
the same measurement. No audio capture, audio generation, saved audio,
external models, network calls, real show execution or device output.

From the repository root with NumPy installed:

    python -m unittest discover -s tests -p 'test_jolight_acoustic_*.py' -v

The tests use only simple synthetic tones and constructed feature evidence.
They establish deterministic causal behavior, invalid-input reset and bounds,
not real-world song segmentation or classification accuracy. No music tracks,
third-party weights, private recording history or annotations are included.

License: EUPL-1.2 for software and tests; CC-BY-SA-4.0 for documentation.
See the [repository licensing policy](../../../LICENSE.md).
