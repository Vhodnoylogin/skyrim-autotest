# Test results and notification eligibility

Queue lifecycle (`queued`, `running`, `recorded`, `blocked`, `delivered`), game
execution, testing outcome, coverage and delivery are separate facts. A game
process or loaded fixture is not proof that the order's testing began. `recorded`
means a raw packet exists; `delivered` means a verified notification receipt.
Neither means tested successfully. No final testing label appears before the
attempt has ended and collection/report checks have completed.
An explicit one-shot autotest release adds independent final report actions for
the mod origin and technical recipient; see [autotest-workflow.md](autotest-workflow.md).
Before factual subject start both recipients remain suppressed. Ordinary and
full-cycle releases preserve their existing behavior.

## Declare the factual testing boundary in new orders

Optional schemaVersion1 `testing` metadata is backward compatible:

```json
"testing": {
  "start": {"kind": "check", "name": "first actual subject check"},
  "checks": [
    {"name": "first actual subject check", "role": "subject"},
    {"name": "later required check", "role": "subject"},
    {"name": "observer quality check", "role": "tooling"}
  ]
}
```

The author defines the earliest factual subject-test checkpoint. For a mod test,
fixture loading and launcher setup normally precede it. For a control-chain test,
launch itself may be the subject: declare `start={kind:"event",event:"phase",
name:"start-skse"}` only if that exact logged event is the intended test boundary.
Automatic boundaries use raw result.checks or steps.jsonl events (`kind`, `name`).
Assisted boundaries use `start={kind:"observation",query:{tool:"inspect",args:...}}`
and require that exact query with a non-null response in observations.jsonl.
All checkpoint evidence must already be included in the verified raw packet.
A named check boundary requires a unique matching row that records a passed
assertion, a returned observation, or an assertion failure on returned data.
Legacy failed checks without typed failure metadata retain their original meaning.
Unrun, unavailable, duplicate, and typed request failures do not establish
test start by themselves. Late/unpinned observations cannot retroactively
establish start. Required check names are unique and have explicit
subject/fixture/tooling roles. Unknown roles, duplicates and missing coverage
never prove subject acceptance.

Older immutable orders remain readable/executable under their prior launch
authorization. They have no declared test-start contract: their reports are
conservatively not_started with startContractAvailable=false and notifications
suppressed. This means start is not proven, not a historical assertion that no
testing happened. Do not modify an old order or raw packet to add a boundary.
A new order requires its own existing owner launch/cycle authorization.

## Complete, restore, collect, finalize, then send

Finalize and return each independent order as soon as its own factual testing
has ended, restoration and collection are complete, and its final report passes
verification. Do not wait for unrelated mods/orders in the same batch, group or
queue, including queued, running or blocked ones. After each completion, process
its eligible outbox entry promptly, before continuing unrelated batch work when
the entry is available. Send order id, mechanical testing outcome and report path
to that order's exact sourceThreadId; no batch-wide recipient list is required.
Mark delivered only after a successful app receipt for that exact target/order.
If delivery is unavailable, retain the pending entry and proceed only with
otherwise authorized work. This does not bypass factual-start, evidence, recovery
or same-origin successor/repeat gates; those are not unrelated batch barriers.

`finish` retains the raw schemaVersion1 packet and legacy executionOutcome.
New completions also log `execution-summary.json`, including both the technical
summary and the independent `processExit` observation. A code requires matching
original `state.json` and `result.json` records and an identity-verified retained
handle for the run-owned Skyrim process. A matching code of zero establishes an
observed exit. An owned normal close also needs the matching executor shutdown
classification. A nonzero code establishes abnormal termination and leaves its
cause undetermined. Process evidence remains visible after an assertion stop or
incomplete collection. Legacy summaries can retain their older labels alongside
an unobserved exit. Original runner steps, state and result remain the source.
Raw packets are immutable, and later notes use separate followup files.

After the same-origin testing work finishes, the operator prepares an external
final-report request and runs `report-ready`. This creates a separate immutable
report, verifies raw manifests and identity, confirms execution done/restored,
and registers eligible or suppressed notification decisions. A still-running or
released queued same-origin successor/repeat defers finalization/delivery.
An interrupted un-restored session requires recovery before report finalization;
do not alter raw evidence to conceal failed recovery. No test start means no app
OR ledger message to the origin, no fake delivered state and no delivery receipt.
Cancelled, withdrawn and pre-test launch failures remain in files/on the board.

```json
{
  "schemaVersion": 1,
  "id": "mod-task-final-report-1",
  "orderIds": ["mod-build1-test1"],
  "summary": "Requested attempt ended; collected evidence verified",
  "collectionFinished": true,
  "dataCoverage": {
    "mod-build1-test1": [
      {"name": "EXACT collect item", "status": "collected",
       "evidence": [{"path": "EXACT VERIFIED PACKET FILE", "sha256": "ACTUAL SHA256"}]}
    ]
  }
}
```

Data coverage must list every requested collection item once when supplied;
statuses are collected/unavailable/not_collected. Collected entries require
references to already hash-verified packet files. The operator verifies semantic
data sufficiency; hashes alone do not establish that a requested measurement is
present. Missing assessment is unassessed and cannot yield successful testing.

```text
python <repository>/polygon.py --root <ROOT> report-ready <final-report-request.json>
python <repository>/polygon.py --root <ROOT> outbox
python <repository>/polygon.py --root <ROOT> delivered <notification-id> --receipt-file <app-receipt.json>
```

Copy `notificationId`, `threadId` and `reportSha256` from one verified outbox
entry. For an ordinary order, the notification ID is `order:<order-id>:origin`.
Record `messageId` only from the actual app receipt or verified record of the
sent message in that exact thread. A successful tool call needs evidence of the
specific message before the operator records delivery. Store these four fields
as JSON. Use `--note` for inline JSON when a file is inconvenient.

Both outbox and receipt submission check the verified final report and its raw
packet. An old eligible report whose factual start no longer verifies is
withheld for review and does not block eligible reports of unrelated orders.
Identical acknowledgment is idempotent. A different acknowledgment for the same
notification is refused. Existing opaque delivered notes remain historical
without receiving a structured receipt retroactively. SQLite checks the receipt's
association with the verified target and report. The operator verifies the app
send or reads back the actual message.

The notification includes the order, testing outcome, final-report path,
notification ID and report digest. Recipients deduplicate on notification ID
and report digest. The origin prepares checks, studies the completed report, fixes in-scope findings,
builds/installs when needed and prepares a new immutable order. These duties are
the same for manual and full-cycle testing; run count alone never requires renewed
repair approval. Honor explicit owner limits and existing task scope. Polygon and
the owner control launch authorization and the shared installation/game slot.
A scenario-only correction retains the actual mod version/build and installed pins.
Preparing the next order grants no additional launch or unbounded cycle.

## Shared-session member reports

Several compatible orders may be tested in one physical game session under
[shared-game-sessions.md](shared-game-sessions.md). Keep separate starts, checks,
coverage, outcomes and exact-origin reports. Finalization still requires the
shared session to end and its environment to be restored; a finished check segment
alone is insufficient. After that common gate, return each ready member report
independently without waiting for unrelated orders or another member's unfinished
report assessment. session-register/next implements this for compatible standard
generic scenarios; see supported scope in shared-game-sessions.md.

## Outcome and coverage

Final report testResult.outcome is tested_successfully, tested_with_errors,
interrupted_external, incomplete or not_started. All required known-role checks
and requested data must be complete/passing for success. A subject check mismatch
is tested_with_errors, not a diagnosed mod defect. A known operational/tooling
interruption after start is interrupted_external. Unknown failed-check roles
remain incomplete rather than blaming the subject. Coverage separately lists
required/performed/passed/failed/not_run/unavailable, per-check roles and requested
data statuses. Earlier subject mismatches and later interruptions are both
retained as subjectMismatchObserved/interruptionObserved flags.
For a uniquely recorded check, a typed request failure, request deadline or
missing-evidence failure contributes unavailable coverage and retains its
failureKind. These interruptions do not count as performed assertions. A
returned-data assertion failure counts against the check's declared role.

Before report finalization, board testOutcome is null. An executing order shows
testingLifecycle=awaiting_factual_start until a packet or final report is
available, and the separate queue status remains running. A suppressed final
decision retains testingLifecycle=not_started, which means start was unproven.
Only proven started-and-ended attempts receive testingLifecycle=completed and a
final testing outcome. This does not certify mod acceptance or authorize repeats.

## Raw provider log pins

New raw packets include `run/evidence/manifest.json` and each exact file declared
by that executor collection manifest, after name/path/hash validation. This makes
native mod logs and SteamVR `.txt` logs usable directly in report-ready dataCoverage
citations. Unlisted files, backups and saves remain excluded. Missing legacy
manifests are tolerated; a present malformed manifest, changed log or escaping
path blocks new packet creation. Existing raw packets are never regenerated to
add these pins; separately retained supplementary manifests remain historical.

This collection fix changes neither assertion outcomes nor measurement quality.
An observed action remains an observation. Sampled holding does not establish
uninterrupted holding during unobserved intervals.

## Explicit executor collection status

Future native `state.json` and `result.json` may add `collectionComplete` (boolean)
and `collectionErrors` (array of `{path, error, segment}` details). A false completion
flag or nonempty errors in either source is an executor evidence collection fault,
even if the other source claims completion or raw checks/result claim success.
Absent/null fields retain legacy behavior; malformed nonnull types fail conservatively.
The consumer does not infer this contract from error text or a `collect-error` log
event alone. The producer records those events and reports raw failure with reason
`evidence collection incomplete`; Polygon preserves the raw outcome verbatim.

`self-checks.json` records `evidence_collection_incomplete` findings with exact
source and error details, and finalization holds shared dispatch for tooling review,
including retry attempts. Execution projects `terminationCause=evidence_collection_failure`
and `collectionFindings`; test projection accepts only hash-pinned native sources.
After factual subject start this is `interrupted_external`, never inferred subject
failure/success. An independently observed subject mismatch remains
`tested_with_errors` with `interruptionObserved=true`; neither finding erases the other.
Before subject start the outcome remains `not_started` and origin notification is
suppressed. Shared members retain independent start gates and exact-origin delivery.

Collection failure does not imply restoration failure. Native restoration must still
finish independently; done/restored/restoreErrors, report-ready and packet identity
gates remain mandatory. `collectionFinished=true` in a final-report request means
the collection phase and assessment have ended, not that every capture succeeded;
missing requested data remain unavailable/not_collected. No old order, packet or
final report is rewritten, no hold is cleared and no new launch is authorized.

## Executor-generated auxiliary technical checks

New executor bootstrap checks may carry typed provenance instead of entering the
origin's required coverage as unknown. This is additive report metadata, not an
order/schema change, launch permission or a reason to recompute an existing report.
Legacy untyped checks retain their unknown classification, regardless of their name.

The producer must append the same check to native state.checks/result.checks:

```json
{
  "name": "new game world transition observed",
  "result": "passed",
  "provenance": {
    "schemaVersion": 1,
    "component": "skyrim-autotest",
    "stage": "bootstrap",
    "role": "tooling",
    "runId": "EXACT NATIVE state.id",
    "checkId": "new-game-world-transition"
  }
}
```

Exactly these six provenance keys are accepted. Version is integer 1; component,
stage and role are the exact constants shown. checkId is unique within the run
and matches `[a-z0-9][a-z0-9-]{0,79}`. The name is descriptive, not an allowlist.
Additional check observation fields are allowed. Supported results are passed,
failed, not_run and unavailable. Emit once before collection:

```python
session.log('executor-check', name=check['name'], result=check['result'],
            provenance=check['provenance'])
```

Pinned state.json, result.json and steps.jsonl must corroborate exactly one
name/result/provenance triple: one result check, one retained state check and one
executor-check event with that checkId. result.id and provenance.runId must equal
state.id. state.order.id must equal the actual packet native owner: the original
order, the retry attemptId, or the shared session anchorOrderId. A direct executor
qualification without an order is insufficient for Polygon subject reporting.
The packet's ordinary hash/identity verification still applies; these are typed
attestations from the qualified executor, not trust in an arbitrary label.

Duplicates, missing/unpinned/mismatched proof and unsupported typing remain
unknown and prevent success. A typed check cannot fulfill an origin's declared
subject start/check, even with a colliding name; executor-check log events never
establish subject start. Required subject/fixture/tooling checks retain the
immutable origin roles. In a shared session, other members' checks are excluded
only by the pinned session manifest; common auxiliary checks and unknown extras
remain visible to each member.

`testResult.coverage` retains required checks and unclassified extras.
`testResult.auxiliaryCoverage` separately lists recognized technical checks,
provenance and performed/passed/failed/not_run/unavailable counts. A healthy
bootstrap neither increases required coverage nor establishes subject progress.
An auxiliary failure after subject start records interruptionObserved and an
external interruption, while preserving any subject mismatch. Auxiliary
not_run/unavailable prevents success. The board displays these technical counts
separately, including retry attempts. Requested data and all completion,
restoration, collection, final-report and exact-origin notification gates remain.
Existing final reports, packets, orders and deliveries are never rewritten or
resent to add this classification.


## Observation-log shape diagnostics

Collector self-checks retain observationShapeDiagnostics with source, line and
actual type. Observation wrappers must be arrays of objects. The shutdown event's
nonnegative integer observations count is metadata; it is recorded as information
and does not suppress actual Observer samples. Unexpected malformed wrappers,
items or query shapes remain explicit collector findings. A parser repair can
collect an already ended/restored run without editing raw logs/results, replaying
gameplay or changing subject assertions.
