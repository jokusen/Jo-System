<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# JoPrint: restricted one-file handoff protocol

The original create-only SSH sender/receiver pair (JoPrint revision
`869474adf3f426597c178dcdb77558a4dd44ef66`) is published separately from
the machine-specific authentication/bootstrap and the HTTP upload
contract. Original source SHA-256:

- `joprint_ssh_receiver.py`: `945bfa73b20d8b479aceab92217d4ad8cac3b9e613c72045d56fc9c2586b25a1`
- `joprint_ssh_upload.py`: `37437f37411dd2917c3e7a2b51cdf2aefbc5fde12c519794c3beeeaab8f307c2`

This separate POSIX protocol is for an operator-supplied, already trusted
and independently configured restricted destination, not automatic SSH
installation. It uses the existing one-file release record validator,
a bounded header and exact byte/SHA-256 check. The receiver writes one
exclusive temporary file in an explicitly supplied owned directory and
uses a create-only hard link, then reads back and verifies the bytes.
It never replaces an existing basename and never sends printer commands.

The public sender has no hardcoded destination or key paths and no default
network transport. The CLI requires explicit `--destination` (non-root
user@host), `--identity` and `--known-hosts` absolute paths. The key and
pin must be owner-only unlinked regular files. OpenSSH is restricted to
the two preconfigured commands, known-host verification and the explicit
identity, with no password fallback, forwarding, agent, or host-key update.
Receipt output is bounded and the child is cancelled on timeout/overflow.
The sender checks the exact stored receipt including strictly typed schema,
size and false print-start flag.

The operator must separately verify the receiver account, forced-command
restriction, destination directory, host key and actual authorized file
transfer before using the live transport. The receiver does not establish
authorization by itself: it relies on that restricted SSH account and the
sender's explicitly supplied one-file record. No installer, keys, private
host details or productive upload locations are included. A file can have
been created even if a later durability/readback/receipt check fails; do not
assume a failure means no stored file and do not retry blindly.

For a fully local test (no SSH, no printer):

```sh
python -m unittest discover -s tests -p test_joprint_ssh_upload.py -v
```

The tests exercise the actual local subprocess receiver in a temporary
directory, concurrent create-only behavior, malformed/trailing data,
strict receipts and bounded dummy-child output. They do not prove the
live forced-command/account configuration, OctoPrint indexing, or physical
print readiness. Neither the HTTP nor the SSH component starts a print.
