# JoDiag pinned offline profile candidate

This is a distinct source-only adapter for JoDiag commit
5011e7216c88fb8cab56f7c2d2cf878d617a80ce, with the exact archived 253-file
inventory and separate source-and-tests fingerprint. It is not registered
in the production owner. No change to the original JoTasks regression
profile, existing grants, scheduler, privileged service or receipt schemas.

The fixed adapter validates a bounded seed plan and builds a single
unprivileged Python argv for a local fixture. No request chooses a module,
command, source revision, root, resource limit or seed range. The owner
must retain its original request and selection; the worker gets only
the synthetic plan. The independent reply review verifies scope, source
inventory, policy, seed order, independently regenerated configurations,
case fingerprints, checks and success/failure consistency. It cannot
establish actual execution, correctness, containment or custody of an
untrusted worker. It never grants work or imports results. JoDiag's own
fixture importer is separately transactional and refuses stale plans.

The existing PR122 exact protected decision review remains bound to its
original JoTasks source. Do not reinterpret it as permission for JoDiag.
For production, implement a separately bound managed profile and protected
single-use bootstrap authorization channel, with root-owned collector,
same-process identity and live owner/sandbox checks, independently observed
cleanup, resource/rescue coordination and exact-job result import. A SIGSTOP
or matching result file alone is not a trusted gate. Do not lower existing
host/resource/approval restrictions or install a parallel timer.

The ordinary subprocess fixture can exercise the exact pinned JoDiag source
and a disposable evidence database. It is NOT a native sandbox or live
JoTasks job. No actual host attestation, root action, hardware, provider,
external delivery or deployment is included.
