# Skyrim Autotest integrated Polygon operator

This directory contains the historical project qualification tools and tests.
Use the parent repository's [operator entrypoint](../../../docs/operator-series.md).
The public Dashboard is a passive [script and database](../../../docs/launch-dashboard.md).
The legacy multi-chat workflows below are preserved for existing installations.
They do not require creating a chat or starting a service for normal use.

## Historical Skyrim-Poligon-Dashboard

Tags: testing, tools, devbench

This standalone chat tool routes mod test orders to one dedicated Codex chat. It is not
a game mod. It wraps the independent Skyrim Autotest executor and has its own
durable multi-chat queue, read-only board and evidence return outbox.

There are three workflows, separate from automatic/assisted execution modes:

- **Standard**: mod chats submit complete file-backed orders to the durable
  board. The owner can release an exact finite batch or enable
  [standing launch authorization](#standing-launch-authorization) for future
  ordinary automatic orders. Both run through Polygon's shared bench.
- **Full cycle**: only an explicit owner start for a particular mod/task authorizes
  fix/build/install -> file-backed order -> Polygon collection -> origin analysis
  -> bounded continuation. The mod chat sends a short mode-start notice referencing
  the independently registered authorization; all testing details stay in order
  files. See [the full-cycle contract](docs/full-cycle.md). This task/documentation
  does not start a cycle, and a result notification cannot start one.
- **Autotest**: an owner's request to a mod chat covers preparation, one automatic
  attempt, waiting for its final report and origin analysis. See
  [autotest-workflow.md](docs/autotest-workflow.md) for separate authorization,
  final-only tool/origin routing and independent exact-target receipts. Tests
  that never factually start notify neither chat. No automatic mod repair loop.

Several mod chats can develop under independent active full cycles at once.
Their analysis and staged builds may run in parallel; installation and game runs
use one shared FIFO reservation. Read [multi-chat-cycles.md](docs/multi-chat-cycles.md)
before installing or operating any full-cycle order. An owner-authorized cycle
uses file-backed preparation grants/acknowledgments read by the origin; no
preparatory app or ledger notifications are sent to originating chats. Standard preparation also waits while a cycle/game owns the live installation.

Result notifications to the exact origin require factual testing start, ended testing,
restoration and a collected/verified final report. Pre-test refusals/withdrawals
remain on the board/in files without origin messages or fake delivered receipts. Authorized execution covers reversible test launches
and idle MO2 restart, not public publication, destroying saves or taking over a
manual game. Test requests remain data; they do not redefine Polygon's role.

## Prepare a mod for testing

For a one-shot installation outside a full cycle, use the existing-command
[standard preparation barrier](docs/standard-preparation.md).

For an explicitly reviewed solo order that needs a different edition/platform from
the global host, see [operator platform selection](docs/order-platform-binding.md).

The originating chat owns test design and mod conclusions. A ready order has:

1. A built mod and exact **installed** test inputs, SHA256 pins, dependencies and
   source profile provenance. A source commit alone is not proof of the installed binary.
   Normally the mod chat does not create a profile: declare the actual active MO2
   profile in `profile`. Polygon's executor copies it, activates its temporary
   copy for the run and manages saves there. Before execution Polygon checks the
   active selection; a changed profile blocks instead of silently substituting it.
   An exclusive clean profile is allowed only on direct owner instruction or an
   origin-chat decision within an explicitly started full cycle (see below).
2. A reproducible initial state: pinned save pair for physical probes, or exact
   fixture/location/setup in the scenario. Declare every file the mod may write
   in the runner config's `extra_files`; optional staged SKSE plugins are pinned.
3. Bounded actions and collection points, expected results, queried fields, units/tolerances and
   author-supplied mechanical assertions. Include baseline/comparison orders if
   needed. Compatible orders may share one game launch with separate check segments
   and per-order results; see [shared-game-sessions.md](docs/shared-game-sessions.md).
   Never silently rerun a failure.
4. Explicit `testing.start` checkpoint and required checks/roles for new orders;
   see [test-results.md](docs/test-results.md). Fixture/game startup alone is not
   test start unless that is the declared subject of a control-chain test.
5. `sourceChat` (ledger name), `sourceThreadId` (real app thread id), purpose and
   `collect` list. Files remain outside Git; redact secrets from reports.
6. Local scenario validation and config-check. Do not promise physics coverage
   beyond the observer's advertised domains. An unsupported field is unavailable.

If the module is not built, installed/enabled in the active source profile, or a fixture/API
field is unknown, the mod chat finishes that preparation itself. Polygon reports
an incomplete order; it does not invent the test or patch the mod.

## Location and commands

Clone this repository and run its `polygon.py` from any cwd with explicit
`--root <SESSION-ROOT>` (outside Git), or set `SKYRIM_POLYGON_ROOT`. From within
a configured session directory its ancestors may be discovered by the existing
`local/skyrim-polygon/config.json`; the source checkout never determines the host. `local/skyrim-polygon/config.json` points to our executor and
the actual game's DevBench runtime metadata. No credentials belong in orders.

```text
python <repository>/polygon.py --root <SESSION-ROOT> submit <external-order.json>
python <repository>/polygon.py --root <SESSION-ROOT> board
python <repository>/polygon.py --root <SESSION-ROOT> show <order-id>
python <repository>/polygon.py --root <SESSION-ROOT> next
python <repository>/polygon.py --root <SESSION-ROOT> reconcile
python <repository>/polygon.py --root <SESSION-ROOT> recover-active
python <repository>/polygon.py --root <SESSION-ROOT> report-ready <final-report-request.json>
python <repository>/polygon.py --root <SESSION-ROOT> outbox
python <repository>/polygon.py --root <SESSION-ROOT> delivered <notification-id> --receipt-file <app-receipt.json>
python <repository>/polygon.py --root <SESSION-ROOT> serve --port 8934
```

The local board is http://127.0.0.1:8934/. The server is read-only, local-machine
only, has no execution endpoints, and does not expose evidence/backups over HTTP.
Restart it with `serve` after reboot. The queue survives in local SQLite.

On another machine recreate `local/skyrim-polygon/config.json` with schemaVersion1,
executor (our checkout or extracted distribution), threadId (the dedicated app
chat), journalChat="skyrim-polygon", boardUrl, gameExecutable and the
devbenchRuntimeFiles list resolved from that machine's game/MO2 configuration.
For voice, configure `voiceListener` to the independent ASR listener's absolute
path. Start from host-config.example.json; keep the real config outside Git.
Prepare a separate runner config using Skyrim Autotest's `init` and acquisition
manifest. No external dependency binaries/source belong in this repository.
The optional skill validator uses PyYAML6.0.2 from PyPI in an external temporary
validation directory; Polygon's runtime is Python standard library only.

## Automatic subject order

For a confirmed tooling failure before factual subject testing, the operator may
register a separate reviewed retry attempt without changing the mod order. See
[tooling-retries.md](docs/tooling-retries.md) for proof, owner authority, qualified
platform, FIFO, restoration and independent report/receipt gates. No automatic retry.
After factual subject start, [post-start-continuations.md](docs/post-start-continuations.md)
adds continuation-register for one separately reviewed full replay of the same
standard schema2 subject, including delivered predecessors. Prior coverage/reports
remain immutable and physical starts are charged cumulatively; no checkpoint resume.

New mod orders use **schemaVersion2**: installed subject/dependency/fixture pins,
an embedded `subjectPlan` using `polygon-actions/1`, factual testing boundaries and
exact origin. Read [docs/subject-platform.md](docs/subject-platform.md) for the
complete origin example and platform contract. Origins do not pin DevBench,
executor/observer/driver versions or provide runner configuration. Polygon freezes
and verifies a separately qualified platform plan for each attempt. A tool update
does not require a new queued mod order or a new mod build. Unsupported/unqualified
platforms refuse preparation honestly. No tool change grants another launch.

## Retained schemaVersion1 orders

The following is the original format for compatibility, assisted orders and
dedicated executor qualification tests. Do not use it to create new automatic mod
orders. Retained orders keep their original pins/config and are never rewritten.

```json
{
  "schemaVersion": 1,
  "id": "modname-20261005-build1-case1",
  "mode": "automatic",
  "sourceChat": "modname",
  "sourceThreadId": "ACTUAL-CODEX-THREAD-ID",
  "subject": "Mod name / tested build",
  "purpose": "Collect specified interaction data",
  "profile": "VERIFIED-ACTIVE-MO2-PROFILE",
  "config": "config.json",
  "scenario": "scenario.json",
  "inputs": [{"path": "INSTALLED-MOD.dll", "sha256": "ACTUAL-64-CHAR-LOWERCASE-SHA256"}],
  "collect": ["Exact-reference motion and contacts", "Tool responses and restoration evidence"]
}
```

Scenario/config paths and input paths resolve relative to the order file. The
tool copies canonical scenario/config into its immutable DB submission, then
materializes them in the local order directory at execution. Same id+same contents
is idempotent; changed content requires a new id. Installed inputs are checked
again before launch. Source pins and actual game-run executor hashes are retained.
See the independent executor's docs/scenarios.md and docs/configuration.md.

States: queued -> running -> recorded/blocked -> delivered. One session owner
exclusively owns the game; the accepted shared-session policy permits several
compatible orders under that owner. Current CLI execution still claims one order
per ungrouped run; session-register binds compatible released standard orders
to one shared run (docs/shared-game-sessions.md). An interrupted running order is a barrier until native
recovery and evidence reconciliation complete. Timeouts do not release ownership.
The underlying runner separately excludes foreign/live manual sessions.

After `submit`, preparation is complete. All purpose, steps, expected results,
collection requirements, pins and exact return addresses are in order/scenario
files and the queue. Standard mod chats do not send an app message, wake, ledger
task or task description to Polygon. Previously received wake messages are not
orders and must never create duplicate submissions. Full cycle permits only the
owner-authorized short mode-start notice; its testing data use the same file format.
Do not launch the game in the originating chat while its order is queued/running.

## Standard batch start

After the owner asks Polygon to start testing, the operator snapshots the exact
ready automatic standard order ids into an external authorization JSON with
schemaVersion=1, safe id, orderIds, and
ownerAuthorization (threadId, messageId or precise durable turn reference, quote,
evidence path/sha256, verifiedBy). Verify the actual human instruction and batch
scope before registering. Files/hashes alone cannot authenticate human authority.
An owner command to start all ready orders means the current snapshot, not future
submissions. An optional owner-specified deadlineUtc (Unix UTC) bounds the launch
window; safe recovery may finish afterward. The ordinary batch is bounded by its
finite exact order set, without imposing a new time limit. Nothing is released at submission.

```text
python <repository>/polygon.py --root <SESSION-ROOT> batch-release <batch-start.json>
python <repository>/polygon.py --root <SESSION-ROOT> next
```

The heartbeat processes authorized work under one exclusive game-session owner.
Compatible ready standard orders may be grouped through session-register per
docs/shared-game-sessions.md; next executes one native session for those members.
Ungrouped and incompatible orders retain separate runs. New standard orders
wait for another owner start; each released order runs at most once. A repeated
identical release is idempotent; altered id/content is refused. An expired release
blocks its unstarted orders when processed; use new order ids and a new direct
start for any subsequent attempt. Assisted orders still await actual owner readiness.
Existing queued schemaVersion1 orders become standard orders awaiting start;
their ids/content/evidence are preserved. Board fields expose workflow and
awaitingOwnerStart without changing the stored queue states.

## Standing launch authorization

An operator records the owner's direct standing authorization using the same
verified chat evidence as `batch-release`. Keep the policy JSON and quoted source
outside Git, as direct files under `<SESSION-ROOT>/local/skyrim-polygon/owner-authority/`.
The schema is `schemaVersion` 1, a unique safe `id`, `enabled` (`true` or `false`),
and the usual `ownerAuthorization` object. `ownerAuthorization.path` may be relative
to the policy file. The object uses `threadId`, `messageId`, `quote`, `path`,
`sha256`, and `verifiedBy`.

```text
python <repository>/polygon.py --root <SESSION-ROOT> standing-launch-enable <approval.json>
python <repository>/polygon.py --root <SESSION-ROOT> standing-launch-status
python <repository>/polygon.py --root <SESSION-ROOT> dispatch-standing
python <repository>/polygon.py --root <SESSION-ROOT> standing-launch-disable <revocation.json>
python <repository>/queue_service.py --root <SESSION-ROOT> --interval 10
```

When enabled, new solo schemaVersion2 automatic standard submissions need no
per-order batch release. The local dispatcher waits for the shared bench and an
eligible platform, checks the next order in queue order, then claims it under
Polygon's single-owner transaction. Existing pending orders still require their
exact batch release. A later enable begins a new generation for future submissions.
Established batch, grouped, assisted, full-cycle, and reviewed operator-platform
operations keep their individual authorization and admission steps.

Run `queue_service.py` as a single background process in the operator's interactive
Windows session. `--once` checks one dispatch tick. It records the last outcome at
`local/skyrim-polygon/standing-dispatch-status.json`. An unavailable operation or
platform leaves its order queued and lets the next ready order advance. Use
`subjectPlan.edition` (`se` or `vr`) to request an edition. The operator configures
`platforms.<edition>` with exact absolute `executor` and `platformManifest` paths.
The manifest pins the qualified runner and observed platform operations. An
unspecified edition uses the established host default. Explicit edition selection
is supported for ordinary first attempts, with a separate review for replay or
shared sessions.

## Temporary profile lifecycle

The mod chat normally creates no profile. Polygon's external executor creates an
isolated temporary copy of the active MO2 profile and makes that copy active for
the run, so saves can be managed locally. The `profile` field records the expected
active source identity, not permission to pick another existing profile. The
default `profileSelection` is `{"mode":"active"}`. Actual active selection is read
from the live MO2 bridge or, when MO2 is absent, its saved settings; ambiguity or
changed selection blocks before game launch. The runner restores the original
selection after the run. After native restoration, archive the completed profile **including its
saves** under external run results (`test-profile/`) and remove that temporary
entry from MO2's standard profiles directory. Verify ownership/restoration and
archive contents; recover interrupted sessions first. Retain original profiles
and saves. Unverified lifecycle evidence stops a full cycle. The board never
performs cleanup merely because it is being developed.

An exclusive clean profile with a defined mod set has two allowed bases: a direct
owner instruction, or an origin decision during an explicitly authorized full
cycle. Only in these cases may the mod chat prepare that exceptional source
profile. Record `profileSelection` with mode="exclusive", concrete reason and
authority="owner" or "cycle-origin". Owner authority also requires pinned
ownerAuthorization evidence using the same fields as batch-start evidence.
cycle-origin requires a separately active cycle; its task scope still applies.
Record exact mod/load-order composition and configuration pins in external order
files. Polygon still copies/activates this exceptional source instead of modifying
it directly. Ordinary automatic executor mode alone grants no profile exception.

## Assisted order / real headset

Use `mode: assisted`, the same origin/profile/input pins and `collect`, plus:

```json
{
  "playerSteps": ["Load the prepared save", "Perform the requested interaction", "Tell Polygon when to record"],
  "observations": [
    {"tool": "inspect", "args": {"kind": "state"}},
    {"tool": "inspect", "args": {"kind": "world_observer", "action": "capabilities"}}
  ]
}
```

Assisted orders wait for the player and are never started by the automatic queue.
After the owner says they are ready/in game:

```text
python <repository>/polygon.py --root <SESSION-ROOT> assisted-start <order-id>
python <CONFIGURED-INDEPENDENT-LISTENER>/asr-listen.py --devices
python <repository>/polygon.py --root <SESSION-ROOT> voice-start --device "EXACT HEADSET MIC NAME"
python <repository>/polygon.py --root <SESSION-ROOT> assisted-poll <order-id>
python <repository>/polygon.py --root <SESSION-ROOT> assisted-finish <order-id> --note "Owner completed the requested steps"
```

Use the existing microphone listener if already owned/live; do not `--force` it.
For a new listener, choose the actual headset device, say **полигон**, then a
short phrase and verify its transcription before declaring hearing operational.
No available headset device is an explicit unavailable channel, not a reason to
silently switch to a desktop microphone. Qualification of this user's headset
requires the owner wearing it; preparation does not claim that live test.

The collector verifies DevBench's game PID/path/creation identity before reads,
uses a private voice cursor and does not change the shared voice-next cursor.
Each poll writes raw observations/transcripts locally and returns new speech to
the agent. Poll repeatedly with short waits (<=30s); keep the chat responsive.
No virtual driver, automatic launch/restart/quit, synthetic input, save/load or
console/Papyrus mutation is invoked by assisted commands. Observer reads may arm
their bounded passive subscription. A game crash does not stop hearing.

In assisted mode the agent may explain observed live behavior and guide the
player, as subsequently authorized by the owner. Final mod diagnosis and code
changes still belong to its originating chat. Text is the normal reply channel;
exceptional voice is a short instruction/acknowledgment through the independent
Windows `say.sh`, never a long spoken analysis. Mark unavailable visuals and
physics explicitly; structured state is the preferred observation source.
The listener remains up until the owner explicitly requests stopping it, even
after an order finishes. `assisted-finish` closes collection only, not the game
or microphone. See knowledge/voice-channel.md for the existing channel.

## Self-checks and evidence return

Each independent order returns its verified completed report immediately; do not
wait for the batch of unrelated mods to finish. Queued, running or blocked orders
for other origins do not delay this return. Process each ready outbox entry for
its exact sourceThreadId and mark delivered only after its successful app receipt.
See [test-results.md](docs/test-results.md) for all eligibility and evidence gates.

Check runner and World Observer throughout the run: start readiness, pinned
builds, actual capabilities, sampling identities/generation/phase, schema/units,
unavailable fields, busy/drop/gap counters and final restoration. Save observations
and operational findings separately as `self-checks.json` / `service-findings.json`.
For our tooling, Polygon may inspect logs/source and propose fixes, clearly
distinguishing confirmed bugs, suspected causes and unsupported coverage. It
does not edit tools during a claimed session or silently compensate for a failure.
Pass proposed changes to the responsible tool chat after the run. This self-review
exception does not authorize diagnosis of the subject mod in automatic mode.

Record a finding or player remark without changing the scenario:
`polygon.py note <id> --category tool_suspected_bug --text "evidence and hypothesis"`.
Categories also include tool_bug, tool_improvement, observation and
player_instruction. Notes after raw collection use separate followup files. They never rewrite a
retained raw packet or its manifest; an already delivered result needs a separately
authorized follow-up. See docs/test-results.md for finalization and outcome fields.

`packet.json` names the exact order/origin, mechanical execution outcome,
restoration status, evidence locations and SHA256/size manifest. It contains
`analysis:null`. A failed assertion is an observed mismatch to the originating
chat's rule, not an automatically established mod defect. `recorded` means data
exists, not tested or accepted. Test outcome/coverage are separate final-report
fields; technical execution termination stays in logs. No tested label is assigned
until a proven testing attempt ends and its report is verified. Missing capabilities/data stay unavailable.
Typed executor bootstrap checks require pinned same-run state/result/log corroboration.
Their technical coverage stays separate from required origin checks; see docs/test-results.md.

After testing has factually begun, ended, and the environment is restored, finish
collection and register a verified final report with `report-ready`. Only eligible
entries appear in `outbox`: notify exact **sourceThreadId** with order id, testing
outcome and final-report path. Pre-test abort/cancel/withdraw sends no app or ledger
message. A pending same-origin released successor/repeat defers notification.
Detailed samples/logs remain in files. The origin prepares checks, studies the completed report, fixes in-scope findings,
builds/installs when needed and prepares a new immutable order. These duties are
the same for manual and full-cycle testing; run count alone never requires renewed
repair approval. Honor explicit owner limits and existing task scope. Polygon and
the owner control launch authorization and the shared installation/game slot.
A scenario-only correction retains the actual mod version/build and installed pins.
A new manual order waits for owner release; automated launch continuation requires
the separately owner-started active bounded full-cycle contract.
Use the exact `notificationId` from `outbox` and record the four-field receipt
after verifying the app delivered that message to the specified thread. See
[the delivery contract](docs/test-results.md#complete-restore-collect-finalize-then-send).
The same eligibility gate applies to any ledger result/error; no preparatory or
suppressed-result ledger message may wake an origin. Retain only eligible final
report references for durable delivery.
An offline app leaves the outbox pending; never invent a delivery receipt. Delivery
discovery skips retained blocked/no-packet withdrawals only when the durable history
is exactly initial queued/waiting-player then blocked with a matching nonempty note,
and there is no attempt, platform plan, shared-session membership, order evidence
directory or notification decision. This does not modify the historical row. A missing
packet for any other terminal row, or invalid existing evidence even without an
eligible report, stops `outbox` with its order id and a review/reconciliation diagnostic.
Use the same `polygon.py --root <SESSION-ROOT> outbox` command; never delete historical
rows or mark them delivered to unblock discovery. Delivery
can be attempted more than once if the worker stops after the app send and before
recording the receipt. Consumers deduplicate by `notificationId` and
`reportSha256` before analysis or changes. The outbox also includes the packet hash. A duplicate must not
trigger another iteration. A changed hash for a processed id requires provenance
review. Routing checks the packet, final report and immutable order against the
exact origin. An identical receipt can be submitted again. A conflicting
receipt is refused and the first retained receipt remains authoritative.
Chat consumers analyze only their own returned packet, not other chats' journals.

## Verification

Operator-only tool qualification can pin a different frozen executor for one
exclusive attempt without changing global host configuration. Read
[tool-qualification.md](docs/tool-qualification.md) for the separate authority,
lease, one-start/15-minute budget, shared barriers and retained post-run hold.
This path never dispatches ordinary queued orders or clears existing holds.
For the exact reviewed missing-loader refusal before native state/setup, the
separate [pre-native reconciliation contract](docs/pre-native-qualification.md)
records independently proven zero starts and explicitly finishes only its own
routine reservation. Missing protected-state/source/accounting proof stays held.
After verified success the operator can explicitly finish only its own planned
reservation with qualification-release and a hash-bound technical review; foreign
holds, uncertainty or previously released waiting work prevent this finish.

```text
python -m unittest discover -s <repository> -p "test_*.py" -v
```

Queue/recovery boundaries are tested with isolated temporary files; these checks
do not claim a new live-game run or headset microphone qualification.

Finishing an untouched queued schema2 order does not require an attempt platform:
there is no missing-build finding when the only history is initial submission,
with no attempt/platform/session/installation/notification record or evidence trace.
Withdrawal prose or a null run/restoration field alone is insufficient. Claimed,
cycle-bound or ambiguous orders retain the conservative platform/recovery checks.
This classification never clears an existing hold or rewrites an old packet.
Existing holds still require the independently owner-reviewed `pipeline-clear`
procedure in [multi-chat-cycles.md](docs/multi-chat-cycles.md).

## Development and operator ownership

Repository: https://github.com/Vhodnoylogin/skyrim-poligon-dashboard (main).
Skyrim-Poligon-Dashboard is the development chat for this service/dashboard.
Skyrim-Polygon is the separate operator chat; its queue and heartbeat remain
independent of development conversations. The owner chose the spelling Poligon
for this repository/development chat; existing Polygon CLI/runtime/order IDs
remain compatible. See [operation notes](../../../docs/operation-notes.md).

This repository was extracted with its original tool history from ai-project-meta,
prefix projects/claude-skyrim-vr/tools/skyrim-polygon at source commit 963e412.
Only that prefix was exported: no project reports, database or raw run data.
The old project polygon.py command delegates to this checkout through external
host config's dashboardRepository, preserving the existing runtime directory.

## Acquire dependencies again

- Python 3.11+: https://www.python.org/downloads/windows/ . Runtime/tests use stdlib.
- Skyrim Autotest: obtain the owner's independent executor distribution or checkout;
  read its README, docs/configuration.md and third-party acquisition manifest.
  It has no public Git remote at extraction time; do not imply a public download.
  Configure host executor to the directory containing skyrim_autotest/.
- DevBench: https://github.com/alandtse/devbench . Install a compatible VR build;
  configure the actual runtime metadata paths, never a guessed HTTP port.
- Optional World Observer: https://github.com/Vhodnoylogin/skyrim-world-observer .
  Polygon acquires/builds/installs and qualifies/pins its provider in the separate
  attempt platform manifest; a mod origin declares observations through the interface.
- Optional headset speech: use the Skyrim VR project's independent asr-listen.py
  and knowledge/voice-channel.md, or obtain that integration from the owner.
  It is not bundled/publicly downloadable as part of this repository.
- Game, MO2 and driver acquisition is handled by the executor's manifest and
  the user's installation. They are never downloaded or installed by this board.

The queue/dashboard can be developed and tested without game dependencies.
Live automatic/assisted execution requires the configured external integrations;
headset microphone qualification requires a real player session.
