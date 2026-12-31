# Signed, single-use exact review transport (source candidate)

This change remains a non-authorizing fixture built on the existing
PR122 protected-decision review and PR129 JoDiag adapter. It does not
change the installed owner, existing job permissions or any root service.

It uses Ed25519 verification via the fixed system OpenSSL executable,
a pinned test public-key digest, sealed anonymous buffers and a
domain-separated canonical envelope. The first challenge is registered
against the exact durable observed intent before publication; replacement
after rollback, copied/serialized challenges, reused decisions, stale or
revoked scope, changed process identity, malformed envelopes and invalid
signatures deny. The transaction caller must commit before publishing
the challenge, and must use the existing owner lock/transaction contract.
On recovery open intents retire without replay. The existing pre-dispatch
owner checks are re-run when registering and retiring signed reviews.
Even a successful match ends in CLEANUP_PENDING and grants nothing.

Codex independently reviewed the original draft and identified clock
consistency, object-local replay, transaction-dependent uniqueness and
expiry during verification concerns. The candidate binds the challenge
to the journal, denies copying, verifies the issuance-to-signing clock
relationship and conservatively checks elapsed wall/boot time again after
signature verification. Database uniqueness remains mandatory.
The fixture uses supplied clock samples and ephemeral test keys.
The signed transport is not yet a production authority or a secure
boundary against hostile code running as the same UID.

A production design must still provide a protected independently
installed signer, pinned public key custody, independent live health/
process observations, durable root-side single-use state, trusted
same-process bootstrap, and a reviewed deployment/rollback. No live
signing key, positive host receipt, production grant, timer or launch
is created by this change. A Codex review is not host authorization.
