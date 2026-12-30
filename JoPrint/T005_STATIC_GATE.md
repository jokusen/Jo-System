<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoPrint: T005 static candidate check

This is the original T005 numerical/program-order checker, separated from
the JoPrint deployment and experimental slicing workspace (source revision
`869474adf3f426597c178dcdb77558a4dd44ef66`, original source SHA-256
`86172602085ae0fc36896a890a94a8162949dd4eef0bdb41caa24f7eb291035d`).
It complements the existing zero-temperature offline technical check, rather
than replacing it. The original source is adapted to reject ambiguous
control characters and to create report files exclusively, never overwrite
an existing source or report.

Run on a **local disabled candidate**, without printer connection:

```sh
python JoPrint/check_t005_gcode.py candidate.gcode.disabled --output new-report.json
python -m unittest discover -s tests -p test_joprint_t005_gate.py -v
```

The report and stdout describe the SHA-256, command counts, travel envelope,
speed/acceleration components, extrusion/retraction, temperature and
start/body/end sequencing. Exit 0 means the finite static model passed;
exit 1 means that the candidate failed or could not be read; exit 2 means
the CLI or report creation failed. The optional report must not exist.

This model is specific to the historical T005 Cartesian millimetre,
absolute-XYZ/relative-E profile. Its numerical limits are assumptions, not
a current firmware or machine reading. Slicer markers and comments are
context, not geometry evidence. This checker does not simulate actual
motion planning, temperature response, homing, endstops, material or print
quality. **Passing is not permission or a recommendation to print.**
No firmware, upload, printer profile, production G-code, or real measurement
is included; no hardware commands are sent. Tests use synthetic text only.
