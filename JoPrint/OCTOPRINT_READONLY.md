<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoPrint: read-only OctoPrint client and offline upload contract

Original JoPrint modules from revision `869474adf3f426597c178dcdb77558a4dd44ef66`
are published together, with the original offline tests. The original source
hashes are:

- `joprint_octoprint.py`: `19ef9756c91f1fc691eb752c6b29458987c780100839ab16826d1fd32e75a6f0`
- `joprint_upload.py`: `d4d8181c626e41eeaca81526d509fca80085c4ef6aa5109f5977ff20f036358b`

The public editions use an explicitly selected, trusted HTTPS origin and
standard certificate/hostname validation; the historical private host,
private key paths, and plaintext status transport are not included. The
read-only status allowlist is enforced at the request transport, not only
at the top-level status method. Redirects and retries are not followed.
No service or connection runs by default.

## Status (Linux/POSIX)

The operator must know the trusted local OctoPrint HTTPS origin and, when
needed, provide its local CA certificate. The examples below use a reserved
non-working address; replace it yourself, not with a URL from a response.

```sh
python JoPrint/joprint_octoprint.py configure-key
python JoPrint/joprint_octoprint.py probe --endpoint https://printer.example.invalid
python JoPrint/joprint_octoprint.py status --endpoint https://printer.example.invalid
```

`configure-key` uses masked input, stores the application key outside the
repository, in the private `~/.config/joprint-public/` directory, and never
overwrites an existing key. It performs no requests. Use only a dedicated
restricted status application key. `--ca-file` accepts a trusted CA file.
`probe` is an explicit unauthenticated GET; `status` reads only version,
connection, printer-temperature and job-progress summaries; it sends no
printer-control commands. The state labels from the three separate reads
are reported independently as `connection_state`, `printer_state`, and
`job_state`. `state_agreement` is `matching` for three identical known
labels, `different` for differing known labels (possibly a transition), or
`incomplete` when a state is unavailable and no disagreement is observed.
Neither matching states nor progress prove physical readiness. The job
response also provides elapsed and estimated remaining whole seconds when
valid; absent/invalid estimates remain null, not zero. These observations
are not atomic and the estimated remaining time is not a guarantee.
Do not copy private keys or real readings to public
issue reports. A chosen endpoint must be trusted by the operator.

## Upload preparation (no transfer)

```sh
python JoPrint/joprint_upload.py capabilities
python JoPrint/joprint_upload.py check-file --file local.gcode --release one-file.json
python -m unittest discover -s tests -p 'test_joprint_*.py' -v
```

The one-file record binds exactly schema 1, scope `one-file-upload-only`,
basename, SHA-256 and `print_released: false`. It must be supplied by the
operator; the checker does not manufacture approval. The optional preflight
is explicit, requires the separately configured upload application key and
trusted HTTPS origin, checks the exact expected restricted account and
remote file identity/hash, and always returns upload disallowed. Stock
OctoPrint 2.0.2 atomic create-only/no-reselect behavior was not proven in the
original experiment; `upload` remains disabled. The multipart request is
only an offline contract, not executable transport. No SSH installation,
printer upload, print selection, start, connect or restart is provided.

All automated tests use artificial keys, files and mock connections. This
publication does not establish a real OctoPrint connection, authenticate a
device, prove current firmware behavior, or release a print.
