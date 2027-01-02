> Historical reference. For current commands see the [native guide](../native-actions.md).

# Per-run executor review

Autotest logs phase transitions, Bridge launch acknowledgements and tool
results as an owned session runs. Its terminal report writes `run-review.json`
alongside the original `result.json` and `steps.jsonl`. The review separates
scenario checks, the exact native exit when available, collection and restoration.
The original logs remain the evidence for mod behavior and thread ownership.
For an instrumented cold VR run, `vrStartup` reports the recorded Room Setup
proof, the SKSE dispatch disposition and the later gameplay readiness result.
The executor preserves raw room, process and Bridge evidence in the run.
The legacy `failedChecks` list includes failed step records, including tool
errors. `failedAssertions` lists only typed failures from available comparison
evidence, in execution order. A missing property or late response stays a tool
or observation failure. The full result retains the reason and the observed
value. Process exit and cleanup have their own fields.
The `execution.failures` list retains the last recorded phase when execution
raised an exception or stopped with a block. It omits tracebacks and error
messages. A historical exception can have an unknown exception type, and older
ledgers can omit explicit blocks entirely.

## MO2 profile startup

When passive Root Builder records a profile decision, `profileStartup` in
`run-review.json` and `result.json` preserves its typed verification, available
cold and post-boot hashes, and affected order files. Accepted registrations come
from the terminal startup proof. An observed `modlistDelta` lists at most 16
new rows and can be present on a refused startup. The `recording` field separately
describes retention of the post-boot file evidence, including confirmed absence
of an order file. Full paths, capture errors and file artifacts stay with the
original state. Older records with an observed delta and no typed decision are
reported as `unclassified`. This technical evidence does not change the subject
verdict or establish that any gameplay started.

## Evidence collection and recovery

`execution.collectionEvents` records the one-based ledger line and last
observed phase for each collection result, error and recovery preservation
event. Before-restart segments remain separate from final collection, even
when the ledger records multiple events with the same phase and segment.
A result's `artifactCount` and `segmentErrorCount` are counts for that collection
operation. `completeSoFar` includes errors accumulated earlier in the run.
Recovery has a separate `recordedErrorCount` for those accumulated errors.
It records whether the recovery event referenced a checkpoint or manifest
digest without asserting that the files were verified by the review.

Malformed collection records retain their line and phase with `valid: false`.
An empty list means the readable ledger contains no collection events. A null
list means the ledger was unavailable. Legacy recovery may not know its
collection status or have a checkpoint. Paths, error text and artifact content
remain in the raw ledger. These entries do not change archived result or
subject verdict, and they do not replace manifest integrity checks.

## Original saves

A scenario with `requireSaveCustody: true` records two read-only inventories.
The baseline precedes profile and game setup writes. The final inventory follows
game shutdown and file restoration and precedes Steam or MO2 reopening.
The comparison covers the MO2 source and original selected profiles' `saves`
directories and the edition's physical `Saves` and `__MO_Saves` directories
under the Windows Documents known folder. A redirected log directory does not
change this scope. Duplicate profile paths are checked once.

The executor retains paths, file sizes, modification times and SHA-256 in
`original-saves-before.json` and `original-saves-final.json`. A missing directory
differs from an empty one. Open writers, reparse points and incomplete scans
leave custody unavailable. Each inventory verifies matching content across two
reads under the original deadline and rechecks metadata after those reads.
This catches different bytes even when the observed file size and timestamps
agree. The receipts contain hashes and metadata. Their scope is a bounded
observation of the read intervals, with change attribution left to independent
evidence.

`outcomes.originalSaves` and `result.json`'s `saveCustody` preserve the verdict
separately from the subject result and known-file restoration. A changed or
unavailable final comparison fails the overall run. Cleanup and archiving the
owned profile still proceed. Recovery preserves a completed comparison.

## Original scenario step evidence

Declared steps write top-level `scenario-step-*.receipt.json` files. Each
`scenario-step-receipt/1` records the run, section, index, frozen step hash,
request attempt count and outcome. Original tool journal rows within the
step carry the same `scenarioStep.receiptId` and request attempt number.
Successful steps continue to write the original `step-NNN.json` result,
with its SHA-256 in the receipt. A repeat of the same file slot retains
the earlier raw response and links its own distinct response file.

Failed receipts include the available last reply and its request attempt
when present. An interrupted process can leave a `started` receipt, which
establishes that the executor entered the step. The journal and run recovery
determine what happened afterward. A started receipt alone provides no
dispatch or completion verdict. Game exit and restoration retain separate
run-level evidence.

## Independent outcomes

`outcomes` version 1 appears in both `result.json` and `run-review.json`.
The executor records initialization, setup, launch, readiness, capability qualification,
scenario execution, optional interactive work, evidence handling and cleanup.
Recovery appends its own stage and preserves the previous failure. Each stage
records its status and last phase. A stage with a typed failure keeps its
failure kind and, when available, the exact scenario step or HTTP status.
`executionStages` in the local result and the original ledger retain the full
reasons. The condensed review omits exception text and response data.

`outcomes.subject` reflects the automated scenario. Before it starts the
status is `not_started`. A completed scenario has a passed verdict even if
subsequent evidence collection or shutdown fails. A factual returned-state
mismatch yields a failed verdict. For a polled assertion, a valid final
observation that still differs at the deadline is an assertion timeout.
Tool errors, unobservable results and interruptions leave the verdict
inconclusive. The legacy `result` and `scenarioResult` remain available to
existing consumers. Historical results without typed stages carry an unknown
subject status and preserve the original `scenarioResult` separately.

A step's optional [observation prerequisites](scenarios.md) are checked
before its subject assertions. When the reply does not establish a required
observation, the step keeps that reply and records `evidence_unavailable`
with the prerequisite's path. The subject verdict is inconclusive.

For a completed or failed polling step, `pollSummary` in the receipt and its
local result check counts successful replies received within the deadline. It
records the first and last such timings in nanoseconds from the step receipt's
monotonic start. An empty reply can count as successful delivery while its
assertion remains unsatisfied. Errors and late replies remain in the original
journal and do not increase the count.

The native exit keeps its first and last exact retained-handle observation
stages. A verified nonzero code alone means abnormal exit. Correlated Windows
Application Error events and hash-verified CrashLogger files appear in
`faultEvidence`. They leave the scenario's verdict and the restoration status
independent. Evidence collection and restoration each record their own outcome.

## Before the game starts

### Bind dispatch to the approved inputs

`config-check --scenario <file>` returns a `runInputPins` object. Keep that
object with the approved plan from the same executor package. A caller can
pass it to `runner.run(..., input_pins=pins)`. For the CLI, write just the
object to a JSON file and pass `run --expected-inputs <pins.json>`. Version
1 accepts any nonempty subset of the available SHA-256 fields. Preserve all fields
when launching the exact validated files.

- `configurationSha256` hashes the normalized configuration after paths
  are resolved. Relocating a file with relative paths may change this pin.
- `scenarioPlanSha256` hashes typed JSON values. Changes in indent and
  object-key order are immaterial. Booleans and numbers remain distinct.
- `scenarioBytesSha256` hashes the exact scenario file, including its
  encoding and whitespace. The bundled local queue supplies this pin.
- `executorSourceSha256` hashes the canonical catalogue of package-root
  Python, header and JSON file hashes. It identifies those files on disk.
  It does not attest loaded bytecode or replace native dependency pins.
- `qualificationProfileSha256` is available with named-profile qualification.
  It pins the checked source order files and declared native provider hashes.

When `plugin_order_pins` is configured, the `skse-predispatch-vfs-verified`
event also retains `pluginOrder`. The rows bind the required active/inactive
plugins to the VFS snapshot's roster digest. `bridgePluginOrderVerified`
indicates a replayable match for that dispatch. Without the opt-in policy,
the ordinary VFS observation carries no activation claim.

The runner compares supplied pins before recovery and setup. For a
mismatch it reports the approved and observed digests for that field.
The archive copies the same source bytes that supplied the catalogue.
The runner rechecks the complete catalogue before setup, after launch,
before subject dispatch and before accepting the scenario result.
The package compiles its own filesystem modules from source and compares
the hashes of the compiled bytes with the catalogue. Portable `run.py`
and the guardian also bypass the initializer's cache before the first
package import. A Python host that imports the package directly starts
from a fresh process and a freshly installed package. An embedding host
that reuses an installation can bypass the initializer's cache at process
startup with `-B -X pycache_prefix=<unused-absolute-path>`. The `-B`
option alone only controls writing bytecode.
The `dispatchInputs` record identifies which pins the caller supplied.
Full-cycle verification checks that record against the archived inputs
when present. Older callers can still run without dispatch pins.

Pin data identifies inputs. The operator controls the profile selection,
launch authority and attempt window independently.

Setup verifies the actual payload used to stage each configured file.
A raw MO2 order snapshot pins the set and contents of `modlist.txt`,
`plugins.txt` and `loadorder.txt` that exist in the source profile.
Autotest copies and verifies those bytes before it makes intentional changes
to the disposable profile. See `profileOrderInputs` for that boundary.
Existing checks for approved MO2 registrations during boot still apply.
A fixture ESS/SKSE pair is checked from the streams being copied before
either file is published to the owned saves directory. The initial SKSE
dispatch rechecks the staged destinations and the copy of the save pair
after MO2 preparation. The original proof is kept in
`preparedInputsAtDispatch`. An initial or grip-fixture load checks the
actual owned pair again before its load request. These observations
identify on-disk files at the sampled boundaries. VFS winner and loaded
module receipts remain separate evidence.

The executor checks the owned MO2 profile's loose-file winners before initial
and replacement SKSE dispatch for files declared in `vfs_pins` and DLLs staged
directly under `SKSE/Plugins`. The original `prelaunchVfs` proof in the dispatch and the corresponding
journal entry retain the Bridge snapshot and verified files. The startup and
restart summaries expose `bridgeVfsRequired`, `bridgeVfsVerified`, and the
verified file count, `bridgeVfsFileCount`. They omit the snapshot and paths.
A refusal at this gate reports `skseDispatchRefusal: "bridge-vfs"` and a dispatch
outcome of `not-sent`.

If MO2 identifies a mapping for a declared `absent: true` path, the reserved
dispatch retains `prelaunchVfsRefusal` and an original
`skse-predispatch-vfs-refused` row. `bridgeVfsRefusal` in the startup or restart
summary cites the journal line and lists the requested path, winning mod and
SHA-256 of a verified loose file, or the identified archive member's container.
The retained refusal includes the observed physical path for loose files.
The executor can retain these identified conflicts when another file in the
same coherent snapshot prevents the full batch from completing. An uncertain
mapping never supplies a verified winner or authorizes dispatch.

Predispatch proofs for more than 128 declared paths use schema version 2 and
retain the agreed `vfsBatchPathLimit`. The original record still describes a
single batch with the same profile and mapping boundaries. Archive readers
validate that the retained limit covers the frozen plan. Smaller batches keep
the existing version 1 receipt format.

For a selected restart, `verify-load` checks the original VFS journal entry
against the frozen file plan and the exact reserved operation. It requires
the entry between the final Bridge target check and the launch reply. The
result reports the journal line, plan digest and file count. Historical
restart archives can be read without VFS evidence when their original
reservation did not require it.
For a run with explicit `vfs_pins`, `qualify-run` also checks the original
initial-dispatch VFS receipt against the journal and launch lineage.

Use `python run.py compare-vfs --left <run-directory> --right <run-directory>`
to compare two retained predispatch samples offline. Add `--left-restart N`
or `--right-restart N` to select a replacement dispatch on either side. The
default on each side is the initial dispatch. The comparison identifies
paths declared on one side and differences in the physical winner or file
hash on common mapped paths. For shared paths with an `absent` observation,
`mappingChanged` distinguishes an unmapped path from a pinned loose winner.
Paths outside each declared plan remain unobserved.
Keep the archive directory containing `state.json` and `steps.jsonl` for each
sample. A comparison with missing or inconsistent proof exits with code 2.

With a validated operator configuration, a refused `run` or `preflight` writes a
technical receipt to `runtime/admission-receipts/<requestId>.json` when storage is
available. It states the phase, failure code, and applicable HTTP status or OS
error code. It uses a safe profile digest, the scenario hash once read, and the
order ID when supplied. Peer response bodies, headers, credentials, and raw
exception text are omitted. The CLI and local order record point to the receipt.
A library caller can read `error.admission` on a pre-registration refusal. Receipt
files are separate from `runtime/runs`, where status and recovery discover runs.

The first atomic `state.json` write registers a run and records `admissionId`.
Subsequent failures in evidence initialization, guardian startup, or heartbeat
startup belong to that run. The independent guardian must acknowledge the run,
request nonce and exact process identity before setup begins. An interrupted or
failed guardian startup is recorded once. A run that stops before setup records
subject status `not_started` and restoration `not_required`. Its legacy
`restored:true` confirms that this run left no setup changes to undo.

When the frozen native policy opts into `npcPersistence`, the executor checks
the owned DevBench registry after gameplay readiness and before scenario
actions. A missing, ambiguous or incompatible `npc_persistence` request schema
blocks the run at `qualify-declared-capabilities`. A persistent fixture also
checks the current descriptor before creation. The request schema confirms
discovery only. Persistent reference and VM identity still require actual
readback from the created actor.

`execution.devbenchCapabilities` retains the phase, check stage, outcome and
names of incompatible fields. Older logs can contribute a `tool-not-registered`
outcome only when the HTTP route, tool name and DevBench registry error all
agree. The summary keeps the observed result, native exit and restoration
independent. An arbitrary HTTP 404 remains an HTTP error.

`execution.gameWaitOutcomes` records the phase and observed calendar result
for each instrumented wait. A native refusal, uncertain request and completed
request with mismatched calendar or cell have separate codes. The original
ledger retains the intent, native completion receipt and actual snapshots.

`execution.engineHitOutcomes` keeps the phase and status of an opted-in hit
witness. A matched row records the exact cause, target, source and projectile
forms and raw flags. The original ledger retains input, capture identity,
clock bounds, loss evidence and the separate health observation. An unavailable
witness supplies no conclusion about how many impacts happened.

A scenario can log `scenario-gate` with `name`, `disposition`, `reasonCode` and
Boolean `required`. The name and reason use short lowercase codes, and the
disposition is `passed`, `failed`, `blocked` or `unavailable`. The review lists
these records with the current phase in `execution.scenarioGates`. It retains
the scenario's reported decision without copying diagnostic payloads or using
the decision to change the recorded scenario result, native exit or restoration.

`execution.providerRefusals` lists versioned refusals declared by a provider
in a completed response. Each row gives the phase, one-based line in the
run's `steps.jsonl`, route, reason code and Papyrus entry point or inspect
provider. A valid scenario receipt locator is included when present. See
[the provider refusal contract](test-extension-observations.md#reporting-refusals).
Arguments and free-form response details remain in the original evidence.
The report keeps provider refusals, transport errors, scenario verdict, game
exit and restoration independent.

`execution.nativePapyrusRefusals` continues to group Papyrus refusals by phase,
script, function and reason code. It also accepts a legacy typed return with a
positive integer `schemaVersion`, `status: "refused"` and a short `reason` code.

`execution.worldObserverAvailability` counts the declared physics and render
statuses of successful schema-1 World Observer snapshots by phase. The
`requested` flag distinguishes a requested physics observation from the
default status in a reference or node snapshot. These counts describe the
domains in the recorded responses. Actual contacts and captured images need
their own evidence.

`execution.captureReceipts` lists successful typed single-image capture replies
by phase and method (`native` or `extension`). It keeps the reply's flags and
typed `captureElapsedMs`. This elapsed time measures the capture operation.
Image exposure timing and rendered contents require evidence from the capture
artifact and its provider. The review omits reply frame numbers, identifiers,
provider names and file paths.

`execution.captureOperationIntervals` lists the executor's client-side timing
for owned DevBench screenshot or burst requests. Each timing record on the
original `tool` or `tool-error` row brackets the request and its blocking wait
and response read, after the executor's health and deadline checks. Provider
discovery and burst-status polls have no timing record here. `requestQpc` and
`responseQpc` are raw Windows QueryPerformanceCounter ticks and `qpcFrequency`
is ticks per second. Compare them only to native observations known to share
the same Windows host, boot and clock frequency. The interval ends when the
client returns or raises. A timeout or asynchronous burst reply leaves later
provider completion unknown, and these bounds never identify image exposure.
The review preserves request errors, rejected replies and unavailable clock
data without changing any verdict. Older ledgers without timing records have
no interval entries.

`execution.driver` summarizes protocol-2 file-driver publications, releases,
status reads and acknowledged commands by phase. A command counts as
acknowledged at most once, with a matching command and a sequence at or above
its recorded publication. A uniquely identifiable publication without a matching
receipt appears as `acknowledgement-unobserved`. Missing or ambiguous publication
identity appears as `uncorrelated`. `execution.driverAcknowledgementTiming`
reports the count and range of boot-clock milliseconds from publication to the
first matching receipt with valid clocks, grouped by publication phase and
whether the exact sequence or a later refresh was observed. It measures when
Autotest observed the receipt, including polling delay and, for refreshes, time
since the original write.
Control frames and command identifiers stay in the original ledger. Driver
acceptance alone does not establish game consumption.

An instrumented scenario can log `native-sampling-window` once per observation
window with `name`, `samples`, `producerSpanNs`, `minSpanNs`, `maxGapNs` and
`maxAllowedGapNs`. `execution.nativeSamplingWindows` retains these source-clock
values and indicates whether the recorded window meets its declared timing.
This is a diagnostic summary. Original observations must still establish
ownership, continuity, sample order and behavior. Older scenarios omit it.

To review a run made with an earlier or frozen executor, point the current
source at the retained run directory. This only reads the files.

```text
python -m skyrim_autotest.run_review <run-directory>
```

The review summarizes error counts by phase, tool and HTTP status. It leaves
request bodies and full responses in the original ledger. Observed failures can
produce improvement candidates for launch, transport, shutdown or evidence
collection. These candidates describe what the executor could expose or verify
better. A clean run can have no candidates. A missing log or unavailable exit
code appears explicitly in the review.

Queue waits, readiness and recovery come from the corresponding executor
events. A recovery requires a ready observation in the same phase as the wait.
Explicitly abandoned startup reads appear by tool and phase. An HTTP status
alone gives no evidence that the request started or was abandoned.
New requests carry a local identifier in the step ledger. The review can
link a gateway error to the recorded abandonment decision for that same
request. Without a matching decision or a provider receipt, an error stays
unresolved even if the same phase contains a later success or an abandonment
for a different request.
For a direct DevBench state or scene read, the exact queued-task
cancellation reply establishes abandonment before execution. A matching
executor abandonment decision leaves the request counted once. Queue
observations still track recovery independently.
For Papyrus, an explicit DevBench reply that the recorded call was
dispatched and its result timed out counts as `dispatchedCompletionUnknown`.
The review matches the requested script, function and timeout. It records
the dispatch while completion and the effect in game remain unknown.
This classification leaves execution and recovery behavior unchanged.

`execution.worldObserverReference3D` counts explicit available reference
observations by phase and FormID. This distinguishes a loaded player from
a fixture that is available to the observer and still lacks 3D. Only a
typed boolean for the requested reference is counted. These are observation
counts. A load deadline and proof of actor continuity remain scenario checks.

For a retained nonzero exit on Windows the terminal report also reads a bounded
Application Error Event 1000 window around the first observed exit. A match
requires the same executable path, PID, process creation time and exception
code. The review keeps the event record number, timestamp, module basename and
fault offset. The event describes where Windows observed the exception. The mod
or engine component that caused it requires separate evidence. An unavailable or
missing event does not change the scenario result, native exit or restoration.

The default replay uses the saved correlation. Add `--query-windows-fault`
to inspect a retained run with the current machine's event log. This performs
one read and leaves the original run directory unchanged.

`collectedGameFaults` summarizes a fresh CrashLogger artifact when the final
collection manifest and copied log hashes agree, the recorded PID matches
the owned process, and the log modification time falls within its lifetime
and near exit. The report keeps the exception, fault location and up to eight
probable stack positions. It leaves raw stack and system data in the collected
log. CrashLogger and Windows Application Error are independent sources. The
summary can preserve diagnostic evidence even when the process exit code is 1
and Windows reports no matching Event 1000.

### SKSE log cleanup

Each SE or VR attempt inventories the top level of its configured SKSE log
directory before setup. Existing names are protected even if the game
truncates or replaces their contents. Log collection can include these files.
The modification-time filter for collection never authorizes deletion.

After process shutdown, collection and file restoration, the runner checks
new logs against the original directory, file ID, link count, creation and
write times, complete evidence bytes, frozen manifest and SHA-256. It requires
the lifetime of an individually verified game process. Ordinary logs also
require Windows to show only that game using the file alongside the reader
and an open handle with write access. Other readers can prevent attribution.
For a closed CrashLogger report after an abnormal exit, the runner requires
the report name and crash time to agree within that lifetime, the matching
edition, an exception header and a single PID in `PROCESS INFO`. The retained
Bridge record can establish an early child exit before DevBench starts.
A fault address outside all modules
can still meet these checks even when there is no module offset to summarize.
Windows deletes through the same exclusive handle used to verify the source.
The copy in `evidence` remains available for review.

When a scenario restarts Skyrim, a previously observed log can contain
additional bytes written after its first collection. The final collector
reads it again and labels older entries `earlierGame` with `fresh=false`
so they cannot qualify as diagnostics of the next game.

`result.json` records `skseLogCleanup` separately from test and restoration
results. `existing` counts collected names already present before setup.
`removed` lists the names, digests, game PIDs and whether a writer was seen
(`writerObserved`). `partial` reports preserved
candidates with reasons, including unknown writers, changed files and locks.
`skipped` means the runner could not establish the cleanup boundary. Older
runs without an inventory receive no retroactive cleanup. Keep ambiguous
files in place. Never clear the entire folder.

The optional VR `console-qqq-grace-v1` shutdown records one owned console
quit intent and observes the original ten-second exit window. Window close is
eligible only after that grace if the owned game remains alive. A console
queue acknowledgement, a Windows close receipt, and a retained process exit
are separate observations. Historical ledgers may have no window close
receipts. A complete shutdown bracket reports the elapsed wait and whether
the game was seen gone by the recorded deadline. Use the native exit code
to determine whether that exit succeeded.

`execution.shutdownConsoleRequests` counts recorded `qqq` calls during
cleanup, including archived runs without a saved grace record. The counters
distinguish a positive queue receipt, an explicit negative receipt and an
unknown result. A missing step ledger yields null. Native exit and restoration
continue to come from their own observations.

`execution.bridgeGameObservations` keeps observations linked to the launch's
Bridge boot and record and to the exact game child. Launch operation state and
the Bridge's reported game state occupy separate fields. The signed time offset
compares when the Bridge observation was logged with the first verified native
exit observation. It measures the order of observations. The native exit code
remains independent of the Bridge report.

`processStartup` separates a recorded loader receipt, admission of the native
Skyrim child, DevBench frames, and verified gameplay readiness. The process
field is `seProcessBinding` for SE and `vrProcessBinding` for VR. In SE this
section also shows the initial SKSE dispatch state.
`devbenchFrames` contains the two advancing samples from the same process,
endpoint and runtime-file generation. The raw `state.json` keeps their
identity and file evidence. `restorationDeferred` marks an unresolved VR
launch that prevents shutdown and restoration. These are startup and
recovery observations. The subject's results remain under `scenarioResult`
and `checks`.

`processRestarts` records each declared replacement in order. It keeps the
registered SKSE dispatch, exact process admission, advancing DevBench
frames, restoration deferral and gameplay readiness after save load as
separate observations.

The dispatch status `operation-readback` means the original terminal Bridge
receipt was recovered using the reserved caller and operation IDs. The ledger
still counts a single dispatch. `shutdownReadback` separately records the
result of reconciliation while cleaning up an abandoned or failed launch.
