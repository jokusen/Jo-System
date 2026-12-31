# Daily offline regression schedule (planning contract only)

The candidate adds a pure planning contract for the reviewed offline
regression. It is not wired to the worker or any timer. No production
configuration, new grant, database schema, credentials, or dispatch.

Proposed first scope: one 24-hour slot relative to an explicitly approved
UTC start, at most seven slots (seven days), at most one open project job.
A slot has one deterministic request ID tied to project, generation, reviewed
policy, start and duration. No backfill of missed slots. The original owner
and unique source_ref remain the intended execution and duplicate boundary.

A fresh (at most five minutes old), separately verified host-stability and
raw-rescue-inactive observation is required, together with the exact active
schedule approval, audit availability, complete consumed IDs, a durable
observed-slot high-water mark, no open job, and no resource denials.
The five-minute freshness and seven-day limit are proposed initial bounds,
not a new authority. Neither current PR98 resource readings nor archive DONE
constitute verified host or rescue evidence.

The function returns only advisory plan status, never execution permission.
The future owner integration must provide authenticated and persisted schedule
approval/evidence, a complete transactional history, and atomic rechecks
of the owner admission/claim gates, including expiry at actual start.
A mere caller-supplied Observation is not trusted proof. Reboot recovery of
already started jobs remains no-replay; revocation must still stop admission.
A scheduler must not be enabled until these missing interfaces, rollback and
separate live acceptance are complete. No provider, hardware or root action.
