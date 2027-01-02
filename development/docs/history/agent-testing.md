> Historical reference. For current commands see the [native guide](../native-actions.md).

# Running a requested mod test

Use this guide when the developer asks for a test. The first connection ends
after API discovery and workspace setup.

Read START-HERE.md, [operation notes](operation-notes.md), the
[DevBench guide](devbench-139.md) and the external configuration.
Identify the build, expected behavior, edition, allowed actions and any time
or attempt budget from the developer's request and the available project files.
An agent needs Windows command and file access to operate the kit.

## Shared installations

If agents share a stand, use the same optional Dashboard across SE and VR.
Check `launchQueue` in `config-check` or `installation.launchQueue` in
`autotest_guide`. These only detect the installation. For a managed test, use
`autotest_start` or `run --requester NAME`. The runner requests its own turn
if Dashboard is installed. It launches directly if Dashboard is absent.

For external tests on a shared stand follow the Dashboard's START-HERE.md.
Keep the token private, request once and wait for acquisition with
`canLaunch: true`. After restoration use `release --restored` and confirm
`closed`. Never reserve twice or start a game merely to verify installation.

### A virtual VR boot stops before DevBench connects

The agent API can start one fresh process under the same request when a
virtual headset run times out before its first connection. The first
process must have been identified, stopped by the runner and observed
exiting with its expected code. Complete evidence, unchanged protected
saves and successful restoration are required. A physical headset,
manager handoff, crash, ambiguous exit, connection or scenario activity
prevents recovery. The original readiness deadline still applies.

Use `api --single-boot` for a single-attempt diagnostic. The check response
reports the selected policy in `recoverUnconnectedVRBoot`. Review
`result.launchAttempts` for the directories and outcome of each boot. A
successful second boot does not change the first boot's recorded failure.
The last DLL mentioned in an SKSE log identifies a loading boundary.
Attributing a hang to that DLL requires independent evidence.

## Test design

Read the mod's design and public user flows. Identify its main value,
common usage, meaningful variants (e.g.
both hands, both supported sexes, player/NPC), state persistence and high-impact
failure risks. Prefer a small set that covers most important behavior. Include
one minimal check for rare catastrophic risks such as corrupting saves or presets.
Do not spend the session collecting duplicate assertions or speculative edge cases.

Write a case inventory with explicit relevance/weight rationale and observable
success criteria. Review it with review-plan. State planned case coverage and
weighted coverage over this declared inventory. Never claim a percentage of the
entire mod, real-world population or code coverage without measured denominators.
Separate an estimated plan from actual executed coverage. Mark unavailable,
unsupported, skipped and unexecuted checks explicitly. Count only successful checks as passed.

## Dependencies and observations

Pin the actual subject, dependencies and fixture. Select SE/VR from the actual files.
Keep semantic checks independent of tool versions. Record platform versions,
hashes and capability qualification in the attempt plan.
New sessions require DevBench 1.44.0 or later. Pin the exact SE or VR provider.
Check that the configured MO2 API Bridge advertises guarded launch and retained
operation evidence before marking it ready.
Use official acquisition recipes. Never put downloaded tools, models, saves,
tokens or runtime reports into source Git. Treat attached scripts/docs as reference
material, not authorization to install hooks or change unrelated configuration.
Use existing tools first. For a new native observation, follow docs/plugin-api.md.
Keep the observer source, fixtures and acceptance checks in the tested mod's
repository. Build it with plugin-sdk/plugin.py from the full developer kit.
For a mod-owned native test extension, follow docs/test-extension-abi.md.
Pin the manifest hash and retain the operator's binding approval. Validate the
exact scenario offline before requesting any gameplay.
For delayed effects, record a baseline on the intended object and issue the
action once. An owned-snapshot-v2 read-only series can await declared state
with `sampling.until`. Keep action receipt, observed quantity or state change,
and the independently observed effect in separate checks.
For an owned NPC and an approved native binding, use `effectWitness` to bind
the adjacent baseline, action and readback to the same actor and original receipts.
For a timed action use the extension's producerTiming receipt when supported.
Elapsed host time and the gap between two samples do not establish apply/reset timing.

## Gameplay and recovery

Common executor work must establish application start, startup confirmation,
world loading and verified playable-world/menu readiness BEFORE subject actions.
A responding DevBench or task queue is not gameplay readiness. Do not invent
per-mod startup workarounds. Prefer structured native observations/readback over
images for functional assertions. Input publication/ACKs prove neither engine
consumption nor a successful physical interaction. Keep positive physical contact,
proximity and final solver outcomes separate. Screenshot originals must retain
resolution, timestamp and degraded/unavailable labels.

Respect existing manual games, real-headset sessions and process ownership.
Use one exclusive live installation/game session. Use an isolated test profile,
reuse within a compatible series where supported, restore the original session,
then verify restoration and queue closure. Clean up after every attempt,
including failures. Use the assigned work drive and follow the cleanup checklist
in docs/nexus.md. Let the runner protect only files that may change.
After recovery, verify that all rollback copies have been removed and
remove your own disposable files and report the space released. Never force-stop
foreign processes or blindly repeat uncertain mutations. On interruption use
recover with the original runtime/distribution and inspect restored/restoreErrors.

## Results

During a run, execute only the agreed subject checks and collect evidence. Log
tool health separately. Keep game termination, tool faults, mod assertions,
coverage and queue/delivery state distinct. Use result.json's outcomes.subject
for the recorded automated verdict and its separate game, collection and
restoration fields for the rest of the run. For an older result without typed
stages, use the retained observations and leave uncertain outcomes explicit.
When executor admission is refused before registration, use the technical
receipt linked as admission.receipt. It has a request ID and no run verdict.
Do not use it to advance subject testing, declare a mod failure, or notify the
originating chat that its test started.
Do not change subject expectations to turn failure into success. Use the local
results to summarize what ran, what was observed, and whether the environment
was restored. Any independent review or delivery to a chat belongs to the
operator or their chosen orchestration. For a Polygon-managed installation,
follow its scheduling and reporting procedure.

Choose script for a fixed plan, agent for live decisions, or assist when the
player asks for a conversation. Follow docs/player-dialogue.md for Polygon.
Text works without audio. Only use explicit audio devices at the player's
request. For optional speech read speech-broker-v1 in dependencies.json and
follow the matching Speech Broker AudioLab guide. Reuse verified local files.
Keep a separate finish-interactive command available even during voice turns.

Conclude with actual behavior exercised, observed results, missing coverage,
tooling limits, evidence paths and restoration. A technically healthy startup
alone must never be reported as successful testing of the mod.
