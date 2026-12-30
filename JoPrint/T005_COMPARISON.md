<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoPrint: offline comparison of T005 seam and extrusion-flow candidates

The original T005 experiment compares two otherwise equal slicer profiles
(aligned seam vs. external scarf seam), and creates a second version of each
candidate whose eligible object-deposition relative E commands from layer 2
onwards are multiplied by 1.03. Startup, first layer, skirt/brim, and retraction
or recovery are not changed. The audit identifies the changed lines and both
hashes. Native slicer statistics still describe the original unmodified flow.

This is the existing original experiment logic, made portable and connected
to the existing [static checker](T005_STATIC_GATE.md). See
[original-source hashes](T005_ORIGINAL_SOURCES.json). No real slicer output,
machine profile, printer reading, print log, G-code, or credentials from the
original workspace are published. The test data is synthetic.

Provide a directory with `aligned/` and `scarf/`, each containing
`effective-settings.json`, `exit-code.txt` and an `output/` directory
holding exactly one `*.gcode.disabled` file and `result.json`.
Both must be successful strict-mode slicer results with a single plate and no
warnings. Supply a separate, caller-owned recorded firmware snapshot (schema
in the synthetic test); its historical numerical fields are checked, **not
read or verified on a real machine**. The intended finite historical case
contains 45 layers starting at 0.24 mm, then spaced by 0.2 mm.

```sh
python JoPrint/finalize_t005.py local-run --snapshot local-snapshot.json --output new-comparison
python -m unittest discover -s tests -p 'test_joprint_t005*.py' -v
```

The two profiles, first-layer executable commands, native and modified static
reports, and each modified E line are compared before any output is written.
The output directory must be new; no original input is changed. Each output
remains named `*.gcode.disabled`; a completed result has a summary and hash
manifest. A failed filesystem write can leave an incomplete output directory;
do not treat that directory as a completed result. The number of selected
moves and extra commanded E are calculations, not measured extrusion.
The program never connects to or operates a printer, changes firmware,
uploads, or starts a print.

**NOT_PRINT_RELEASED** remains the only outcome of a successful comparison.
This is not a general G-code rewriter or validation of geometry, actual
firmware, actual machine motion, temperature, filament, or print quality.
The original T005 experiment is not a current production printer profile.
