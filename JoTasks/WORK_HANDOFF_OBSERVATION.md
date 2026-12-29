# Manual Work delivery observation

`jocontrol_handoff.py` exposes the existing scoped Work handoff observation
without binding the public implementation to a private GitHub installation.
Provide trusted repository name and numeric ID, workflow ID and path in
`ReviewPins`, a previously registered handoff record and a read-only callback
`read(repository, endpoint) -> ReadSnapshot(data, complete)`. The callback
must authenticate the requested repository, collect complete responses
(including the complete commit-file list), and mark incomplete responses
as such. The observer never invokes GitHub or a provider by itself.

The existing software-scope contract validates the request marker, scope
marker, single parent and complete changed-file set. Both PR branches and
the independent target base are pinned. The newest exact workflow run is
observed, rechecking list/detail attempt and state and current draft PR.
A newer unresolved association or changed rerun cannot reuse old green CI.
A verified source with no matching CI can yield a pending receipt only.

These are workflow-level observations, not job/step-level proof, source
authorization, assignment approval, provider execution or owner completion.
The existing owner remains responsible for independent authorization,
functional evidence and all state transitions. No new queue or service
is included. Tests use synthetic complete GET snapshots.
