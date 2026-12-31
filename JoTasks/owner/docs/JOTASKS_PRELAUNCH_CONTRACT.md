# Single-intent prelaunch review (design candidate only)

The current scoped v2 receipt binds a schedule/project/generation/policy and
source, not the particular reserved unit or its process. The independent
observer can inspect an already running workload or an inert stopped
diagnostic; neither proves containment of a later different launch. The
existing owner requires a scoped receipt before activation/admission/claim,
and the existing issuer is fixture-only. Do not turn a diagnostic into
a positive receipt or bypass these checks to break the circular dependency.

The next reviewed design must distinguish a separately authorized, inert
preparation stage from permission to execute a regression. Bind the exact
durable one-use intent, request, project, generation, policy, boot, unit,
source, pinned launcher, command digest and wall/boot expiry. An independent
trusted observer must qualify the exact held bootstrap which would actually
execute the workload, not a different diagnostic or later newly created unit.
Recheck invocation, process start, cgroup identity, namespaces, health,
resource window, source/launcher custody, and unchanged approval before any
transition. Hold a stable process handle; PID or path strings alone are not
sufficient. No general shell, external command input or worker-supplied
success flag may be trusted. A durable retirement/cleanup path must handle
timeout, revocation, process exit, owner crash, clock/boot changes and
uncertain handoff without replay. Existing JoData lock and priority gates
must remain effective.

The new pure contract compares fixture records only. A matching result
is explicitly non-authorizing, never a receipt. The 30-second bound matches
the existing issuer lease duration; it is a candidate review bound, not a
change to deployed policy. Production work remains: an independently
reviewed trusted collection/held-bootstrap lifecycle, exact durable
transaction and one-use handoff, safe cancellation/readback and independent
tests. In particular SIGSTOP on the old inert diagnostic and resuming it
cannot run a real workload; do not replace that diagnostic with an executable
workload merely to get a positive observation. The actual held mechanism,
authority source and crash-safe handoff need a separate design and review.
No existing receipt, schedule, service, owner, root operation, provider or
hardware action changes in this candidate.
