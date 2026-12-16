# One operator-owned candidate qualification

This is a separate tool-only admission path, not a subject/mod workflow. Ordinary
orders never select executable code. The operator independently verifies a direct
human instruction and exact tool scope before using this path. No command here
grants that authority or clears an existing hold.

All commands use the SAME `--root` and SQLite queue as Polygon. Never use a second
root, direct run.py invocation or global executor replacement as a workaround.
Candidate validation is offline; the implementation tests use a fake executor and
do not attest live Skyrim, headset hardware or the new candidate's correctness.

## Operator request

Prepare external JSON (paths relative to this request unless absolute):

```json
{
  "schemaVersion": 1,
  "kind": "tool-qualification",
  "id": "vr-candidate-qualification-1",
  "order": "order.json",
  "executor": "frozen-executor",
  "maximumActualGameStarts": 1,
  "maximumWallSeconds": 900,
  "deadlineUtc": 1900000000,
  "cumulativeActualGameStartsBefore": 123,
  "launchAccounting": {"path": "reviewed-accounting.json", "sha256": "ACTUAL-SHA256"},
  "reason": "Exact tool qualification scope independently reviewed",
  "verifiedBy": "Actual operator identity",
  "ownerAuthorization": {
    "threadId": "ACTUAL-OWNER-THREAD", "messageId": "ACTUAL-HUMAN-MESSAGE",
    "quote": "EXACT-SCOPED-HUMAN-INSTRUCTION", "verifiedBy": "Actual operator identity",
    "path": "owner-evidence.txt", "sha256": "ACTUAL-SHA256"
  }
}
```

The accounting JSON has cumulativeActualGameStarts (same integer), verifiedBy and
reason. Verify the actual cumulative counter independently; examples are not a
baseline. The order is a dedicated schema1 automatic qualification with explicit
testing boundary/checks/collection, active profile, no cycle and no exceptional
profile. Config paths must be absolute for relocation into frozen attempt files.
Only generic sequential scenarios are supported, without console/game tools,
restart selectors, physical probe kinds or postSteps. Owned save/load is allowed;
it is not a process restart. The candidate's validator and restart-budget planner
must accept the scenario with zero reserved restarts.

Registration and dispatch recognize an existing supported pre-dispatch abandonment as
settled only after verifying its exact two-event lifecycle, zero starts, unchanged
accounting, original-request hash, pinned review/owner evidence and lack of any
qualification hold, attempt or native dispatch artifacts. A bare `abandoned`
label, missing/changed evidence, unknown status or active owner still blocks.
This read-only recognition changes no historical row, grants no launch authority
and introduces no new abandonment/clearance command. Dispatch rechecks the same
historical evidence while excluding only its current qualification identity;
changed or contradictory old evidence after registration still blocks dispatch.

### Skyrim Autotest full-cycle qualification

Set `scenarioContract` to `skyrim-autotest-full-cycle/1` on the operator request to
select this route. It accepts the reviewed SE and VR scenarios, including
stock controls and direct Vive for VR. Each scenario is admitted by its
edition and semantic SHA-256. The executor receives the original scenario bytes.
The dedicated order declares the `phase` event `start-skse` and the exact check
list. The optional controller jump remains a diagnostic.

Autotest `a8907ce70804e1b8165473e5b8269d6c821fbabb` also supplies reviewed
timed variants of all three scenarios. Generate them with the frozen executor's
`prepare_owned_snapshot_example.py --timing --full-cycle` recipe. Those variants
exercise the native extension after the owned checkpoint load and before quit.
The operator configuration pins both extension manifests, the staged DLL and
Papyrus PEX, and the PEX's physical VFS winner. The Dashboard pins the exact
configuration bytes and verifies that both its original and frozen copies yield
the same normalized configuration, scenario and executor fingerprints.
With an executor that returns `qualificationProfileSha256`, the Dashboard
also verifies the named source profile receipt against the original order's
three file pins and passes the profile fingerprint to the runner. The receipt
binds the edition, source profile path and name, source order inputs and native
provider hashes. The frozen and original configuration checks must agree on
that fingerprint. Archive replay also checks the full set of dispatch pins
reported by that executor. Earlier candidates retain the four-field contract.

The order pins `modlist.txt`, `plugins.txt` and `loadorder.txt` from the selected
source profile and that MO2 instance's `ModOrganizer.ini`. For a profile other
than the active one, the order uses `profileSelection.mode: "exclusive"` and
`profileSelection.authority: "owner"`. The `ownerAuthorization` object must
match the operator request's direct owner evidence, including its absolute path.
The executor creates and archives its own working profile. The enabled profile's
files and the original save custody remain part of the native verification.

The offline check validates locked input files, the named source profile and a
zero-restart budget. Dispatch repeats that check on the frozen files and stores
its response as `qualification-inputs.json` before native admission. Collection
pins the complete native evidence archive, runs the frozen candidate's
`qualify-run` verifier and retains `full-cycle-verification.json`. A successful
tool qualification requires all matching native proofs, including the exact
edition, run ID and source scenario SHA-256. A timed result also requires
`dispatch-inputs` tied to the retained input receipt, `prelaunch-vfs` and
`native-timed-example`. A base configuration with explicit VFS pins requires its
`prelaunch-vfs` proof. The existing check projection is
still retained for diagnostics. An unqualified result retains the lease and its
archive for review. The worker rechecks the live queue reservation and holds
immediately before recording its SKSE launch intent. The one-start cap, deadline and independent accounting apply
in both routes. The contract is unavailable to ordinary mod orders.

### A new qualification after an unresolved historical count

Historical uncertainty does not become zero or an observed minimum when the owner
authorizes a new bounded test. For that case only, set the request's explicit
`cumulativeActualGameStartsBefore:null`. Its separately pinned accounting review
must contain explicit `cumulativeActualGameStarts:null`,
`accountingStatus:"historical_unknown"`, nonempty `verifiedBy`/`reason` and
`historyPins:[{"path":"prior-packet.json","sha256":"ACTUAL-SHA256"}]`.
Paths in historyPins resolve relative to the accounting review. Each unique pin
must match a final packet registered in this same queue, with a supported
qualification packet kind and explicit `cumulativeActualGameStartsAfter:null`.
Missing fields, an empty history, invented/unregistered history, a known count or
changed packet bytes refuse registration or dispatch. The history and accounting
review remain pinned through collection and retained in the new result evidence.

The new attempt still requires its own current owner authority, no competing
holds/owners, exact native start accounting, one physical start at most and zero
reserved restarts. Its `actualGameStarts` records only that new attempt, while
both cumulative fields stay null even on success or a proven zero-start refusal.
A successful new qualification does not repair or qualify the historical run.
No counter epoch, history reset, automatic hold clearance or old-order release
is introduced. The existing integer-baseline behavior is unchanged.

Registration pins request, order, configuration, scenario, inputs, staged plugin
sources, fixture ESS/SKSE, owner evidence, accounting, host config and dashboard
Python source. It inventories all candidate files except Python bytecode/cache;
links/reparse points are rejected. Keep sources/configuration frozen through
collection/recovery. This code is explicitly being qualified, not accepted as a
globally qualified platform by the result itself.

## Safe ordering around a stale hold

1. Refresh native process/worker/profile, installation and durable ownership
   evidence. Independently verify current human authority and launch accounting.
2. `qualification-register <request.json>` registers the immutable plan and adds
   `qualification-<id>` to the SAME pipeline holds. It permits an existing
   unrelated hold, but refuses existing active job/session/retry/installation
   owners and unfinished qualifications. It never launches or clears anything.
3. `qualification-check <id>` validates config/scenario/restart budget in a fresh
   candidate process, without running/recovering/configuring the native runner.
4. Obtain separately scoped human clearance for the old hold, then use the
   existing `pipeline-clear <old-hold> <clearance.json>` protocol after refreshing
   safety evidence. The qualification hold MUST remain: ordinary queue dispatch
   stays blocked throughout. Do not release old batches or invoke `next`.
5. `qualification-run <id>` explicitly selects only this qualification. It
   refuses every other hold and any shared/installation owner, and atomically
   transitions prepared to running. It never selects from ordinary queues.

The parent freezes the plan and records dispatch intent before spawning a fresh
child. The child rechecks all pins, current authority, active profile and shared
ownership; records native admission once; imports only the pinned candidate;
uses the executor's native SessionMutex/preflight/guardian/restoration. It refuses
unfinished candidate-runtime sessions before automatic native recovery could
touch them. A bridge launch wrapper permits one launch request and rejects a
second or expired request; scenario restart slots must be zero. Counting still
uses distinct owned native game identities, never launcher PID/request counts.

The parent waits at most 900 seconds (or the earlier authority deadline), kills
and waits only for its exact child on timeout, and retains the shared hold while
the independent native guardian restores. Safe restoration may finish after the
test authority expires. Timeout never admits another attempt or clears ownership.

## Collection, uncertainty and recovery

For ended and tracked-restored execution with unresolved exhaustive accounting,
the separate explicit [held diagnostic recording](qualification-held-diagnostic.md)
can finish collection without clearing the genuine hold or inventing a count.

`qualification-collect <id>` verifies native done/restored/result and archived
nonempty copied profile/removal, calculates cumulative real game starts, retains
raw manifests and projects declared test coverage into a separate packet. Input,
tool and host pins are rechecked; final packet and evidence hashes are verified on
subsequent reads. Requested data remain unassessed pending tool-chat analysis.
Raw execution success alone is not a qualification claim. No automatic app or
ledger message, outbox entry, tested mod label or provider activation is generated.
After factual start/end/restoration/collection, the operator may return the final
tool report to its exact tool origin under existing human messaging authority.

A child that ended before native admission has a zero-start diagnostic packet and
no factual test notification. After admission, absent/ambiguous native accounting
is unknown, never zero. More than one run, unverified ownership/restoration/archive,
missing child completion or multiple real starts retain the running barrier.

`qualification-recover <id>` invokes recovery in a fresh pinned candidate process
only after the exact worker has ended (recorded child exit, or exact native worker
identity verified dead). It refuses live/unknown workers and foreign unfinished
candidate sessions, uses the native mutex, never launches, and then recollects.
The specific admitted missing-loader refusal with no native state has a separate
explicit [pre-native reconciliation and finish](pre-native-qualification.md).
It requires original source exports, reviewed accounting/control flow, either a
real protected baseline or exact audited write-free source-prefix proof, and
fresh ownership/safety checks. Current inventory is never a historical baseline. Missing proof
retains uncertainty; this is not a general failed-qualification release.
`recover-active` points to qualification collection rather than ordinary recovery
while a qualification is running. No generic timeout takeover is provided for an
unknown worker or unproven admission with no native state; those require review.

The qualification lease persists until the operator reviews recorded completion.
Use `qualification-release <id> <technical-review.json>` to close a finished
single-start run after verifying the collection and restoration. A failed test
with that evidence can finish without a second human authorization.

```json
{
  "schemaVersion": 1,
  "kind": "tool-qualification-release",
  "qualificationId": "vr-candidate-qualification-1",
  "packetSha256": "ACTUAL-REGISTERED-FINAL-PACKET-SHA256",
  "verifiedBy": "Actual operator identity",
  "summary": "Technical review of the exact failed packet and completed restoration",
  "reviewedExecutionOutcome": "failed",
  "collectionReviewed": true,
  "nativeCompletionReviewed": true,
  "restorationReviewed": true,
  "archiveReviewed": true
}
```

The review records the runner outcome as `passed` or `failed`, independently of
the qualification verdict and assertion coverage. The release command requires
recorded status, exactly one actual game start, complete collection, final packet
and evidence hashes, exact dead worker and owned process identities, no current
game or loader, and verified restoration with the original profile archive intact.
The pinned child exit must be 0 for a passed execution or 1 for a failed execution,
and the native result must match the reviewed outcome. A timeout, unproven
restoration, unknown start count, or missing pinned archive evidence keeps the
reservation held. The native mutex and SQLite write transaction serialize the
final check and the removal of this reservation.

Previously prepared reviews with `successfulResultReviewed: true` remain valid
under the original success requirements. A declared non-asserting
`observe:true` step with the `tooling` role may satisfy its observation
requirement in that review. The original incomplete or unavailable coverage
stays in the packet. Ordinary reservation completion neither grants platform
qualification nor authorizes another start.

Any other hold, active owner or installation, pending qualification, queued order
bound to this exact lease for atomic admission, or unfinished native session
blocks completion. Ordinary jobs, retries and shared sessions may remain queued.
Their existing authorizations and statuses stay intact so normal dispatch can
consider them after the slot is free. Repeating the same review is idempotent.
Release preserves the packet, accounting, and review.

Old stale holds and genuine or uncertain recovery holds retain their existing
independent owner-reviewed clearance protocol. `qualification-run` refuses
redispatch of the same qualification after release.

Artifacts: `local/skyrim-polygon/qualifications/<id>/`; plan is also immutable in
the qualifications SQLite table. `qualification-show` and `pipeline-status` expose
the admission/lease status. This protocol changes no global host configuration.

## Bounded operator series

An operator can register a series member with `register_qualification(path,
series=True)`. Check other ready work before each attempt. The caller must
supply authority covering the whole series. Each registration still has a
unique ID, one possible dispatch and a fresh accounting reference. The caller
runs the qualification and requests technical release. The queue does not
launch games automatically.

For terminal `blocked` use the original outcome in the technical review.
A restored failure before game dispatch additionally requires an explicit
integer `reviewedActualGameStarts` of zero, original dispatch and worker
records, no game intent or game identity, no scenario checks, no live owned
process, a verified archive and complete evidence. A release never turns an
attempt into successful qualification. A prepared series member rejected
before dispatch may be closed with `cancel_unused_series` using the existing
prepared-abandon audit. The transaction rolls back on contradictory history.
