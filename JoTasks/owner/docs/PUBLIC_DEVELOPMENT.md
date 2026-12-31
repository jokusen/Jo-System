# Public development: project boundaries, provider routes and verification

This is the public developer-facing part of the original project-boundaries,
provider-resilience and development-reliability documents. It describes the
existing owner implementation, not a second development service or a grant to
operate an installation.

## One development owner, separate runtime domains

| Domain | Projects | Responsibility |
| --- | --- | --- |
| Development | JoControl, JoTasks | Goals, priority, provider routing, signed requests, result and CI evidence. Only the existing JoTasks owner writes its SQLite queue. |
| Home | JoHome, JoEnergy | Home observations, heat pump, PV, sensors and separate home UI. Device operations require their own authorization. |
| Events | JoStage, JoLight, JoCam, VisionLab, JoPower | Audio, virtual simulation, lighting and separately authorised physical outputs. NullOutput and manual safety boundaries remain distinct. |
| Data and diagnostics | JoData, JoDiag | Data organisation, storage and vehicle diagnostics within their own scopes. A development request does not authorise deletion, storage recovery or vehicle operations. |

The development centre can develop each domain without sharing runtime
authority, credentials, data or device output. A JoHome development request
is not a heating command; a JoLight source change is not a DMX or power
output authorisation. It is not necessary to create another scheduler,
database writer or model-provider queue.

## Current provider-selection contract

The routing policy v3 uses deterministic preferences for supported public
project requests: Codex for concrete implementation and tests, Gemini for
documentation and general development, Work for analysis, reviews and
architecture. These are selection rules, not measured provider rankings.
An explicit supported provider remains binding. An unavailable explicit
provider refuses admission; automatically routed work can consider another
locally ready, permitted provider before admission.

The selected provider and routing evidence are in the signed request. Once
admitted, no uncertain model turn or uncertain GitHub write is replayed, nor
is an admitted job silently switched. Older signed routes retain their
contract. Local readiness is not proof of account-side availability or
remaining quota. No extra paid API or account is required by this reference
profile. The protected cross-project worklist has a narrower, explicit
Codex/Gemini provider boundary; see [worklist](JOTASKS_WORKLIST.md).

## Contribute against the existing implementation

The public source location for the owner and its UI is this directory,
`JoTasks/owner`, not the historical private operating record. The
read-only adapters in the parent directory are compatibility surfaces, not
another owner. See the [root contribution guide](../../../CONTRIBUTING.md)
for normal branch and PR workflow, and the [reference README](../README.md)
for the current synthetic reference profile.

1. Establish the exact base commit, relevant capability and scope before
   editing. Reuse an existing implementation or test instead of starting
   a parallel solution.
2. Use a clean, separate checkout. Preserve other work; never reset or
   overwrite an unrelated dirty checkout.
3. Reproduce the actual problem with a focused regression; verify the
   existing path and relevant full suite. Work from the exact tested bytes.
4. Push a scoped change only after verifying the expected parent and branch.
   Bind the test and independent review result to the exact submitted head;
   protect branch/PR identity and verify main after an authorised merge.
5. A Git commit, passing test or reviewed source package is not proof of
   a live installation, physical device behaviour or an authorised write.

The root CI and owner-reference CI already exercise the relevant suites.
From this directory a disposable Linux reference checkout can run:

```sh
sh scripts/run_local_regression.sh --environment
sh scripts/run_local_regression.sh
```

These tests do not start a provider or real device. Keep operational
configuration, private repository bindings, user credentials, source data,
host histories, signed production grants and real worklists outside public
source. The reference profile intentionally uses synthetic bindings and
isolated local state. A real operating profile requires separate tested,
authorised local configuration; the public reference is not an installation
or an automatic migration of an existing owner.

The user-visible goal remains one natural development request to the
existing owner, followed by verified results and only the next supported
task. Do not equate automated routing with permission for wider changes.
The current source update implements the bounded cross-project worklist;
a prepared snapshot is not a live synchronization or a grant.

Adapted from the original documents `PROJECT_BOUNDARIES.md`,
`PROVIDER_RESILIENCE.md` and `DEVELOPMENT_RELIABILITY.md` at revision
`ccd1a612`, omitting historical private host/deployment records.
Documentation: CC BY-SA 4.0.
