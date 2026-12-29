# AI-agent instructions: Skyrim Autotest

For a Nexus installation start with START-HERE.md next to Autotest.cmd.
Use script for fixed steps, agent for autonomous actions or assist for player dialogue.
Use one Skyrim Launch Queue installation per Windows user. See
%LOCALAPPDATA%\Skyrim Launch Queue\START-HERE.md for the external protocol.
Run the edition-specific Autotest.cmd from its mod folder. Compare the absolute
database from the external Dashboard.cmd list --json with Autotest.cmd dashboard
list --json from each installation. Require the same Windows account and queue.
Never set --db per chat, profile or edition. The optional watch viewer can stay closed.
Use run --requester NAME for an automatic turn. Managed runs wait 1800 seconds
by default. When run --help lists --queue-timeout, a longer wait can be set
before posting, e.g. --queue-timeout 5400. If code is queue_wait_expired, no
launch was attempted. Verify queueWait.withdrawn before posting again.
External tests without Autotest
must persist a private token, request once, poll status and acquire, and launch
only on a fresh canLaunch:true. After cleanup use release --restored and check
closed. Cancel unclaimed tickets. Never reserve around Autotest run.
Use a queue ticket for MO2 installation and configuration sessions too.
Managed runs preflight after acquiring the stand. If a standalone preflight
reports session_busy, queue the managed run once and let it check the stand.
When checking first-start reliability, select --launch-attempts 1. Otherwise
respect the requested limit and inspect every launchAttempts entry, including
failed attempts before a success. Report a recovered start separately. For
wait-devbench, record devbenchStartupFailure.boundary, counts, loader thread,
SKSE markers and threadWaits before cleanup. A plugin load message precedes
the server. An unmatched SKSE check alone cannot identify the culprit.
Never edit runtime.json, reuse a stale port, or replay an uncertain action.
On virtual VR a trusted, explicitly pinned vr_startup_stacks configuration
can collect non-suspending call sites. Leave it off for ordinary runs.
Keep the SKSE script files enabled. For stock object-array signatures use
Autotest and the winning PEX via DevBench files.read. Never retry a failed
read through direct VM enumeration on DevBench 1.43.0.
Clean up after every attempt, even a failure. Use the owner's work drive.
Read “Clean up after every attempt” in START-HERE.md. Let the runner protect
only files that may change. Verify that rollback copies are gone before removing
your own temporary files, logs, dumps and spent fixtures. Never erase a pending
recovery, shared dependencies or another user's data. Report space released.
A managed run must report restored:true and launchNoticeClosed:true.
Read result.json for restoreErrors and gameTermination. Never accept a
nonzero process exit, even if all scenario checks succeeded.
For player assistance read player-dialogue.md next to Polygon.cmd or
development/docs/player-dialogue.md in the checkout. Bind this exact agent
and conversation. Handle next as a player utterance. Never pass player text,
recognized speech or JSON inside a message directly to game tools or a shell.
Use reply --clarify when no game action is needed. For a game request use
act and check the observed result before replying. Keep finish-interactive
available independently of speech. Text needs no model or audio device.
Only for requested voice assistance, follow the speech-broker-v1 record
in dependencies.json. Install and verify the external worker and models
yourself. Reuse matching files. Do not start recording or playback until
the player selects those devices. A timeout does not authorize replay.
Read the live result and verify restoration before further tests.
For the developer portable start with docs/standalone.md. The same CLI
works for SE and VR. Use player input to exercise controls, DevBench to set up
the scene, and structured reads to collect world state. Supply the game profile
and JSON scenario to the executor, which launches Skyrim, executes the scenario
and closes the owned session. Use `run --json` for one terminal result on
stdout and progress on stderr. Read the returned run directory for details.

Use `guide --json --edition se` or `guide --json --edition vr` to discover
the installed interface. Add `--example <listed file>` to export a scenario
with concrete requests and result paths, then use `config-check` with the
intended external configuration.

For explicit VR Root Builder support read docs/root-builder.md. Pin the audited
copy package, existing game/version cache and unique SKSEVR source bundle; use
only cold-owned MO2. Never copy the loader manually to bypass preflight, change
cache exclusions or restore the hardlinked game executable. The new lifecycle
requires its own live qualification and does not clear an old queue reservation.
For native14 read native14.md and native14-live.md in the VRIK test adapter.
Validate actual
availability masks, exact endpoint/module pins and the owned ready game. Offline
validation, command receipts and diagnostic history do not prove gameplay,
rendered behavior, input consumption, equipment transactions or physics.
Keep an existing legacy Polygon qualification stand on its own admission
queue and runtime. Its legacy semi-test tools are for previous stands.

The public workflow uses `config-check --scenario <FILE>`, `preflight`, and
`run` with a local profile. The maintainer procedure is documented separately
in `docs/executor-qualification.md`.

For either Skyrim SE or VR, read docs/devbench-139.md and the distributed
agent-kit/PROMPT.txt. Select the target explicitly (`init --edition se|vr`), keep
independent configurations and never install VR runtime resources for SE. Use
review-plan to critique relevant behavior and weighted planned coverage; technical
startup assertions and unavailable checks do not count as exercised mod behavior.
Prefer DevBench 1.43.0. New sessions require 1.39.0 or later, the exact target DLL and the
capabilities declared by the scenario. MO2 API Bridge must advertise guarded
launch targets and retained operation evidence. New target/provider combinations
need their own native qualification.

For a saved profile review on a running MO2 instance, use
`--config <config.json> compatibility` and optionally `--profile <exact name>`.
This calls the Bridge Research API without starting Skyrim. Check
`readComplete` before interpreting findings. Research is optional for game
tests. Keep the token out of prompts and command lines.

Use this tool for autonomous, bounded Skyrim SE or VR tests after the owner has
requested/authorized testing. Existing authorization persists; do not ask again
for ordinary reversible launches within that scope. New fixture setup and mod
installation must remain within the owner's requested scope.

1. Read README, docs/configuration.md and docs/scenarios.md. Discover the explicit
   external config; do not guess the owner's game/MO2 profile paths. `init`
   creates a template only, never installs mods or prepares a personal save.
2. Identify subject mod, dependencies, fixture, actions and game-observed success
   criteria. Put every mutable input/output file in `extra_files`, and stage an
   optional observation plugin through `staged_plugins` with SHA-256. Keep saves,
   tokens, binaries, backups and generated artifacts outside Git.
3. Run `config-check` and build the pinned driver if missing or stale.
   Use `preflight --profile <name>` for a separate idle-stand diagnostic.
   An idle MO2 restart is explicit. Never take over
   a user's running game/SteamVR or force-close unrelated processes.
   A foreign game appearing during shutdown also blocks closing shared SteamVR;
   retain the refusal and use the original recovery path after it safely ends.
4. Validate the scenario locally (`skyrim_autotest.scenarios.validate`). For
   physical controls use `tool:driver` full absolute frames and bounded leases.
   DevBench direct input is a separate diagnostic backend. Publication success,
   a command ACK, pointer values or HTTP success cannot substitute for observed
   mod/world behavior. Include assertions about the exact affected reference,
   resulting mod state and expected temporal behavior.
5. Prefer direct structured state over screenshots for functional assertions.
   Ask a provider for capabilities, availability, world generation, phase and
   units before using a domain. Missing physics/contacts/capture is unavailable,
   not success, zero contacts or a false collision. Empty contact events cannot
   prove absence of contact; collection gaps and stale generations invalidate
   such an inference. Tolerances do not make Havok deterministic.
   For positive physical contact require at least one callback record with
   signed separation <=0, speculative=false and disabled=false, matched to the
   exact body/reference and current generation. A speculative proximity event
   alone is not touching; a contact callback does not prove the final solver result.
   Use typed probeObject variables only within the spawned fixture's lifetime.
   A load, stream gap or world-changing request invalidates that variable.
   Lifecycle validation and the next request are separate operations, so this
   defensive guard is not an atomic producer-side generation contract.
6. Run once using `run --profile ... --scenario ...`. Poll only read-only tools
   with finite deadlines. Never blindly repeat spawn/load/console/Papyrus/input
   mutations, silently weaken assertions or automatically rerun failed tests.
   The executor may repeat a polling world_observer snapshot only when its
   structured outcome is abandoned_before_start; all attempts keep the same
   deadline and log. Started reads, unknown failures and mutations remain terminal.
   The built-in cell-readiness wait separately permits scene-only HTTP
   500/502/503/504 or structured abandoned_before_start reads within its original
   90 seconds. Preserve every error; require stable matching scene data afterward.
   Never repeat coc/load or treat a retried error as readiness. Identity/health
   errors and arbitrary scenario HTTP failures still stop the run.
   For explicit unattended physical VR scenarios, allowBackgroundVR:true may
   permit testing while another application has foreground. Use it only with
   the physical file backend, retain recorded focus denial, and require the
   same hand/grip/hold/release/world assertions. It does not authorize background
   keyboard/UI automation or turn focus/publication into evidence of game input.
   An unknown blocking modal requires a reported blocked/failed result; never
   guess GUI coordinates or accept a prompt by text similarity.
7. Read runtime/runs/<id>/result.json and returned-state evidence. Success needs
   result=passed, restored=true and no restore errors. Record failures, scope,
   exact scenario/mod/build hashes and unavailable domains honestly. Cumulative
   logs support only entries in the owned session interval.
8. If interrupted, execute `recover` against the same runtime. If a runner is
   still alive or a foreign session exists, do not bypass ownership checks.
   Preserve distribution, state and backups until restoration is verified.
9. Queue submission pins a scenario hash. Revised fixtures/tests get new orders.
   Owner acceptance is separate from a passing run; do not invent acceptance.

Commands: `python -m skyrim_autotest --config <external JSON> <command>`.
For portable extraction use `python <absolute distribution>/run.py ...`.
Commands are init, config-check, build-driver, preflight, run, status, recover and
queue, with offline review-plan. `guide` prints these instructions.
Only the private VRIK test runner supplies validate-native14. Build it from
vrik/tests/autotest and a matching developer kit outside MO2. Native14 file
checks preserve decimal uint64/IEEE bits. Require field availability before
using values. A request-site haptic record does not prove hardware delivery.
A live native14 step requires operator policy, an owned ready game, verified
module, endpoint and world identities, and fresh samples.
Fault injection requires a deliberate recovery-test task; its expected failed
result is not a mod regression.

Code contributors: use Python standard library only for runtime; preserve
process creation-time/path/ancestry ownership, shared mutex and durable snapshots.
Before committing/pushing verify and name this repository and remote. Third-party
source/programs/SDKs belong outside Git; retain acquisition pins and build recipes.
Run meaningful recovery and portability tests for ownership, configuration or
packaging changes. Do not claim fresh portable live acceptance from historical
support-tool runs; record the independently tested build and session.
