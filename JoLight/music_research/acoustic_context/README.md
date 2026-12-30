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

## Original multi-scale novelty comparison

`MultiScaleContext(rate)` and `AdaptiveContext(rate)` are the two
original experimental acoustic novelty observers, using the existing
`AcousticContext` descriptors and adjacent past windows of 1, 2 and 4
seconds. Both return only causal novelty candidates (not semantic sections).
The adaptive version additionally keeps a bounded prior-only median/MAD
history; it requires prior observations before judging novelty. Time gaps,
invalid PCM and silence clear evidence as described by the observers.
Neither is connected to automatic lighting or a live capture path.

Run the shared original numerical fixture, from repo root:

    python -m JoLight.music_research.acoustic_context.novelty_probe

Results are JSON on stdout; no file, audio or network output. The original
probes were joined and an incorrect assertion on a newly opened socket
was removed. The four constructed scenarios are a gain change, repeating
tone distributions, a new distribution and a returning distribution, at
16/48 kHz and two gains. This compares **16 cases per candidate** using the
original rule: the complete expected event count and every event within
3 seconds after its corresponding transition. The fixed version passes
16/16 (example change 12 s → 13.25 s; return 20 s → 21.5 s);
the adaptive version passes 8/16 and misses all expected transitions in
the other eight. It remains a research candidate, **not an improvement
approved for production**. No real songs, genre claims, output cues or
measured show quality are inferred from the synthetic score. Results
are tested for causal prefixes, consistent block-size behavior, bounded
memory and invalid-input/gap resets. The original source SHA256 values are
in `ORIGINAL_SOURCES.json`.

License: EUPL-1.2 for software and tests; CC-BY-SA-4.0 for documentation.
See the [repository licensing policy](../../../LICENSE.md).
