# AI-agent instructions: Skyrim Autotest

For an independent installation, start with docs/standalone.md. The same CLI
works for SE and VR. A model with local terminal access can validate a JSON
scenario, run it and read result.json. The optional human-input channel is a
separate mode.

For explicit VR Root Builder support read docs/root-builder.md. Pin the audited
copy package, existing game/version cache and unique SKSEVR source bundle; use
only cold-owned MO2. Never copy the loader manually to bypass preflight, change
cache exclusions or restore the hardlinked game executable. The new lifecycle
requires its own live qualification and does not clear an old queue reservation.
For native14 read docs/native14.md and docs/native14-live.md: validate actual
availability masks, exact endpoint/module pins and the owned ready game. Offline
validation, command receipts and diagnostic history do not prove gameplay,
rendered behavior, input consumption, equipment transactions or physics.
If the operator has selected Polygon, follow its admission and never bypass it
with a direct run or another runtime root.

For an executor qualification through Polygon, follow `docs/executor-qualification.md`.
Check the operator configuration and local inputs with `config-check --qualification --scenario <FILE>`.
For an existing automatic draft, `review-draft --draft <FILE>` can separate fresh
filesystem observations from a historical admission in a pinned installation receipt.
Use the matching extracted package and `python run.py qualify-run --edition se|vr
--run-directory <ARCHIVE>` to verify the complete archive from each edition
separately. This reads preserved files only. Keep `not-qualified` outcomes and
their specific failed gates rather than inferring acceptance from `passed`.
Pin important loose ESP/NIF inputs with `vfs_pins` in the operator config.
Declare `absent: true` for a path that must stay unmapped in the owned profile.
Review the combined `vfsPlan` in config-check. Use `compare-vfs` on two retained
run directories to review sampled physical winners and hashes. Keep gameplay
assertions about activated records or rendered geometry separate from that proof.

For either Skyrim SE or VR, read docs/devbench-139.md and the distributed
agent-kit/PROMPT.txt. Select the target explicitly (`init --edition se|vr`), keep
independent configurations and never install VR runtime resources for SE. Use
review-plan to critique relevant behavior and weighted planned coverage; technical
startup assertions and unavailable checks do not count as exercised mod behavior.
New sessions require DevBench 1.39.0 or later, the exact target DLL and the
capabilities declared by the scenario. MO2 API Bridge must advertise guarded
launch targets and retained operation evidence. New target/provider combinations
need their own native qualification.

For headset-assisted voice delivery read docs/assisted-voice.md. Use the host's
supported heartbeat plus skyrim_autotest.voice_inbox, an exact operator thread and
a private cursor. Do not claim continuous accompaniment from listener health or
queued speech. A pending delivery requires prior-response/action reconciliation;
never repeat uncertain game mutations. Keep transcripts/receipts outside Git.
For new sessions use docs/voice-v2.md: buffered admission/dispatch, actual first
reply, then final completion. New input must not wait for an earlier ACK. The
active host adapter requires an explicitly initialized/upgraded v2 inbox; never
change an existing inbox's source queue or replay old requests. Whole-utterance
voice_listener captures independently of ASR and stores raw audio externally.
Only final complete speech supplies requests, still requiring intent review.
Preserve the live singleton until the owner's explicit stop/replacement transition;
offline replay does not qualify live latency or perfect recognition. Quick status
and screenshot replies precede lengthy analysis while game mutations retain order.
"Give me items" means inventory by default; world spawning requires explicit
wording/scenario. Screenshot requests use assisted_capture with spoken countdown,
exact manual-game identity and headset output, one capture and verified actual
file. No focus takeover, keyboard shortcut or automatic retry. Read the voice
guide; file verification still requires viewing the actual picture.

Optional companion commands (no executor --config needed):
For buffered sessions use `voice_inbox ... admit --wait 2`, host `dispatch`, actual
first-reply `reply`, and completion `ack`; see the v2 guide for exact arguments.
The following `claim` example is retained for explicitly legacy v1 inboxes:
`python -m skyrim_autotest.voice_inbox --inbox <EXTERNAL> --thread <UUID> claim --wait 30`
returns immediately on new speech. After processing use the same module's `ack`
with --id, --sha256 and --response-ref. For one owner-requested screenshot:
`python -m skyrim_autotest.assisted_capture --out <EXTERNAL> --id voice-<SEQ> --identity <GAME-IDENTITY-JSON> --port <VERIFIED> --voice-output <EXACT-DEVICE>`.
The identity file contains the existing game's {pid,birth,path}. A missing game
is capture unavailable; neither companion starts it. Detailed voice docs and
the Codex host adapter live in the source repository.
For missing speech despite ASR health, use `python -m skyrim_autotest.microphone_probe`
to enumerate shared Windows inputs, then --device <UNIQUE-FRAGMENT> --seconds 6
--output <EXTERNAL-JSON>. It saves no audio unless --wav is explicitly supplied.
Measured signal is not human-speech qualification; coordinate actual owner speech
with the sample, inspect headset/streaming mute/permissions, and never silently
switch to a desktop microphone or restart the manual game.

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
3. Run `config-check`, build the external pinned driver if missing/stale, then
   `preflight --profile <name>`. An idle MO2 restart is explicit. Never take over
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
queue, with offline review-plan and validate-native14. Native14 file checks
preserve decimal uint64/IEEE bits; require field availability before consuming
values. Request-site haptic records do not prove hardware delivery, and file
validation does not establish a live provider or authorize a run. See
docs/native14.md in the source/portable kit. `guide` prints these instructions.
The optional executor-local native14 step additionally requires operator policy,
the common owned game/bootstrap, module/endpoint/world attestation and fresh
samples; see docs/native14-live.md. It is not an attachment/takeover command.
Fault injection requires a deliberate recovery-test task; its expected failed
result is not a mod regression.

Code contributors: use Python standard library only for runtime; preserve
process creation-time/path/ancestry ownership, shared mutex and durable snapshots.
Before committing/pushing verify and name this repository and remote. Third-party
source/programs/SDKs belong outside Git; retain acquisition pins and build recipes.
Run meaningful recovery and portability tests for ownership, configuration or
packaging changes. Do not claim fresh portable live acceptance from historical
support-tool runs; record the independently tested build and session.
