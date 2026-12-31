# Additional resource deferral for the fixed JoTasks regression

This extends PR97's read-only observations, in the existing project owner
only. No new queue, scheduler, provider, credentials, daemon or database
schema. Existing permission, generation, source and custody checks run
first and remain mandatory. No grant is issued by a resource observation.

Before claiming an already-authorized fixed offline regression, the owner
reads current resource/JoData observations. Any required unknown measurement,
free space below 32 GiB, available RAM below 4 GiB, memory PSI full avg10
above 1%, I/O PSI above 5%, running archive tick, or unknown JoData evidence
defers that unstarted job for 60 seconds. The queued job retains its original
ID, priority, generation and zero attempts; no unit or retry is allocated.
Existing worker ordering can select another due job. The existing audit
records a resource_defer event only when its reason changes. The worker
rechecks after the due time, never replays an execution. A successful
observation removes only this additional denial, not any other gate.

Pending archive work without an observed active tick is not raw-rescue
clearance. The general host/rescue and unattended approvals remain separate.
Swap is informational. An observation is not a reservation across services:
a JoData tick or resource pressure may begin after the sample. Existing
sandbox limits still apply. No running work is killed, suspended or changed
by this gate; revocation, recovery, diagnostics, other job profiles and
provider handling are unchanged. This is not a global dispatch guard.

The resource profile version, thresholds and wait interval are part of the
regression scope binding; a new explicit project approval is required.
The previously revoked pilot grant stays revoked. No production installation
or activation is authorized by this change or its tests.
