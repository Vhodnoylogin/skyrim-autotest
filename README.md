# Skyrim Autotest

## Autotest 0.11.0 candidate

The [action guide](development/docs/native-actions.md) covers the main menu,
the character editor, dialogs, notifications and SkyUI in this branch.
The [six SE and virtual VR checks](development/docs/acceptance-0.11.0.md)
used shared Launch Queue 0.7.0 and MO2 API Bridge 3.0.1. See the
[test procedure and limits](development/docs/interaction-tests.md) for the
separate RaceMenu VR 2 exit fault. Use the stock VR editor for unattended
restart. This candidate has not been published.

## Autotest 0.10.0 and Launch Queue 0.7.0

[Install and run actions at 0.10.0](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/native-actions.md) |
[Migration and release notes](development/docs/release-0.10.0.md) |
[Game adapters](development/core/README.md) | [Concepts](concepts.md) | [Goals](goals.md)

The Windows x64 core runs in Skyrim through SKSE and DevBench.
A controller uses MO2 API Bridge 3.0.0 and Launch Queue 0.7.0 to manage
the session. The game, scheduler and Dashboard need no Python installation.
Use the matching packages together. See [test coverage](development/docs/native-rc-acceptance.md)
for the exact builds checked. Only download a release once it is published.

## Previous generation

The following downloads and Python instructions apply to 0.9.0 only.

**Published baseline · Skyrim Autotest 0.9.0 and Launch Queue 0.6.0** · Windows x64 · [Release notes](https://github.com/Vhodnoylogin/skyrim-autotest/releases/tag/v0.9.0) · [SHA-256 checksums](https://github.com/Vhodnoylogin/skyrim-autotest/releases/download/v0.9.0/SHA256SUMS.txt)

Skyrim Autotest gives coding agents a local API to test your mod in Skyrim SE, AE or VR. Supply a test scenario or let the agent prepare one from your expected behavior. The runner starts the game through a temporary MO2 profile, executes the test and reports both the observations and restoration status.

Install [DevBench 1.44.0 or later](https://www.nexusmods.com/skyrimspecialedition/mods/181326) in each test profile. See the [setup guide](development/docs/nexus.md) and [native dependency guide](development/docs/native-dependencies.md).

## Published downloads

| Archive | Install |
| --- | --- |
| [Skyrim Autotest SE / AE 0.9.0](https://github.com/Vhodnoylogin/skyrim-autotest/releases/download/v0.9.0/Skyrim-Autotest-SE-AE-0.9.0.zip) | Install in the SE or AE test instance. |
| [Skyrim Autotest VR 0.9.0](https://github.com/Vhodnoylogin/skyrim-autotest/releases/download/v0.9.0/Skyrim-Autotest-VR-0.9.0.zip) | Install in the VR test instance. Includes the virtual headset and controller driver. |
| [Skyrim Autotest Physics 0.7.1](https://github.com/Vhodnoylogin/skyrim-autotest/releases/download/v0.9.0/Skyrim-Autotest-Physics-0.7.1.zip) | Optional. Choose the same edition and any combination of Geometry, Havok, CBPC and FSMP observers. |
| [Skyrim Launch Queue 0.6.0 (Dashboard)](https://github.com/Vhodnoylogin/skyrim-autotest/releases/download/v0.9.0/Skyrim-Launch-Queue-0.6.0.zip) | Optional. Install once outside MO2 if multiple agents share a Windows account. |

**Upgrading a shared test PC** — Finish outstanding runs and recovery. Install [MO2 API Bridge](https://www.nexusmods.com/skyrimspecialedition/mods/194799) first, replace each Autotest core, then [upgrade Launch Queue](development/docs/launch-queue-install.md). Update all Autotest clients to 0.9.0 before installing Launch Queue 0.6.0. Autotest 0.6.4 rejects that queue.

Use standalone Windows x64 CPython 3.11 or newer. A virtual environment launcher can give the guardian a different process ID and prevent startup. Follow the [MCP setup guide](development/docs/nexus.md#connect-an-agent-by-api) to register `run.py api` in your agent client.

**First connection** — Paste the [setup prompt](development/common/src/main/agent-kit/PROMPT.txt) into your agent. Point it to the installed `SKSE\SkyrimAutotest` folder. It reads the API, prepares private folders for results and temporary files, reports what it can verify and waits. You can describe your first task in your own words later.

**When you request a test** — The agent can use `autotest_example` and `autotest_check` to prepare a scenario. Only `autotest_start` starts the managed session. Call `autotest_status` to verify completion.

For virtual VR input the [MO2 core](development/docs/nexus.md#virtual-headset-and-controllers) works in a fresh runtime with no driver download or Visual Studio Build Tools. Check `installation.vrFileDriver` in `autotest_guide` for `ready=true` and `source=bundled`. Autotest stages the verified files for a managed session and restores the original driver afterwards.

[Requirements and setup](development/docs/nexus.md) cover DevBench 1.44.0 or later, MO2 API Bridge, matching SKSE scripts and Address Library. Older Skyrim runtimes and GOG have separate compatibility requirements and are outside the SE/AE test.

To [check saved SE and VR profiles](development/docs/profile-compatibility.md) on a running MO2 instance, use `python -I -B -X utf8 run.py --config <config.json> compatibility` or call the **Bridge Research API** directly. Research owns the analyzer. Autotest verifies the target and reads the report. Skyrim stays closed. This optional check needs no source checkout.

In **script** mode the executor runs the prepared steps without a model. In **agent** mode the model reads the world and chooses the next command. In [**assist** mode](development/docs/player-dialogue.md) you play and give the paired agent a message or one spoken request. Polygon returns the reply. A separate local Speech Broker worker handles optional speech. [Skyrim Launch Queue](development/docs/launch-queue-install.md) is a separate utility with an optional viewer. When Dashboard is installed, both editions reserve one shared launch slot and retain it through cleanup. The executor starts and restores each owned session.

With [DevBench 1.44.0 or later](development/docs/configuration.md#devbench-inputs), the executor can batch menu reads, query a reference position and heading in one game task, check array signatures using the active SKSE scripts, check required plugins before loading a save and verify the MO2 save mapping with a private nonce. It detects support from the running game. See the [VR mapping options](development/docs/vr-save-mapping.md) before changing a pinned provider.

All three modes support operation without voice models. [Agent setup](development/docs/player-dialogue.md)
covers the external Speech Broker installation, WAV verification and explicit device selection.
No model weights or private recordings are included.

## Developer setup

From a checkout use `python development/tools/build/run.py --help`.
The module commands below assume an installed package or a portable extraction.
For a checkout use `python development/tools/build/run.py` in place of `python -m skyrim_autotest`.
See [source paths and offline checks](development/docs/source-tree.md) and [how to build the Nexus packages](development/docs/source-tree.md#windows-x64-nexus-packages).

The [legacy Polygon operator](development/docs/operator-series.md) remains in developer builds for existing qualification stands. Use its existing queue and root on those stands.

The core installer combines the shared executor with the selected edition.
The [developer components](development/docs/release-components.md)
include a legacy semi-test pack for earlier stands. The core includes the game edition and common runtime. Dashboard and the physics observers have separate downloads.

[Run Skyrim Autotest on your own PC](development/docs/standalone.md) for the local setup
and commands for operators and models. Both game editions include player input,
scene control through DevBench, game observations, an automated game lifecycle
and a model-neutral scenario interface.

The earlier **0.4.0.dev0** source candidate reconciles the privately retained
runtime with this repository, preserving the agent guide, examples and existing
source tests. Read [compatibility and qualification limits](development/docs/runtime-source-reconciliation.md)
before selecting its provider/startup contracts. It is not a newly qualified VR
platform. Earlier version entries below describe their historical scoped builds.
New sessions require [DevBench 1.44.0 or later for Skyrim](https://www.nexusmods.com/skyrimspecialedition/mods/181326).
The live listener must confirm a successful load before Autotest admits a saved world.
The [provider contract](development/docs/configuration.md#devbench-inputs)
explains the required evidence and optional features. Earlier patched builds are
historical recipes. Pin any custom provider and check its capabilities separately.
The [cold VR startup recipe](development/docs/vr-startup.md) describes the owned SteamVR
Room Setup admission, per-run image checks and recovery.
The [per-run review](development/docs/run-review.md) records executor behavior and highlights
possible improvements from launch, tool and cleanup observations.

Version0.3.10 uses a separately pinned DevBench native startup-menu interface for
the explicit SE New Game policy. It reads/selects/confirms the actual movie before
Papyrus VM initialization; the0.3.9 main-menu Papyrus read timed out in qualification.
Real native New Game and world readiness remain mandatory. Provider and executor
source tests do not establish live acceptance; see [session lifecycle](development/docs/se-session-lifecycle.md).

Version0.3.9 on this branch adds bounded read-only settlement of an
exiting owned process's stale inventory row, preserves the original guardian
recovery cause, and offers explicit SE New Game UI startup before an unchanged
cell-based subject. These changes need their own live qualification. Read
[session lifecycle and qualification](development/docs/se-session-lifecycle.md).

The branch also contains the unqualified 0.3.8
[semantic preset/link adapter](development/docs/morph-presets.md). The native-tested SE
baseline remains the exact 0.3.7 configuration in [SE setup](development/docs/se-qualified.md).

Version0.3.7 prepares background activity only in the copied SE profile and waits
for native dataLoaded/Main Menu events before probing SKSE tasks. World readiness
and action assertions remain separate mandatory stages. Its exact SE configuration
completed the21-step native smoke on2026-10-26; this includes a separately staged
DevBench `alwaysActive:true` configuration. Read [qualified SE setup](development/docs/se-qualified.md)
for the tested build, repeatable setup and limits; the generated template alone
does not supply this configuration.

Version0.3.6 includes the exact [modern DevBench acquisition/build recipe](development/docs/devbench-modern-se.md)
for the SkyrimSE1.7.104 candidate and records its separate SDK configuration.
The provider passed offline compilation/tests and the later bounded SE smoke
described above; it is not bundled in the agent kit. Existing safety guards
from0.3.5 remain unchanged.

Version0.3.5 refuses owned-process shutdown when an unowned or unidentified game
is present, before stopping the shared VR runtime. It rechecks between shutdown
groups and releases only its own input first. The0.3.4 live attempt did not reach
DevBench readiness; no gameplay/data qualification is claimed. See
[validation and retained limits](development/docs/validation.md).

Version0.3.4 adds an explicit pinned Root Builder5.1.1 copy-mode lifecycle for
cold-owned VR launches. It validates the source SKSEVR bundle before deployment,
checks the actual deployed bundle and preserves Root-source/overwrite/cache
changes during restoration. See [Root Builder contract](development/docs/root-builder.md).
Typed assertions also validate actual returned JSON primitives and arrays.
Source tests do not establish live qualification of this new launch path.

Version0.3.3 adds the optional owned-session `native14` read: exact endpoint and
declared loaded-module checks, bounded fresh native samples, explicit load/body
transition comparisons and transactional evidence tags. See the [VRIK test adapter](development/docs/source-tree.md#private-test-adapters).
It does not attach to another runner or qualify a new platform without a game run.

Version0.3.2 adds read-only native14 result validation (now in the VRIK adapter), exact
uint64/IEEE preservation, mask-aware measurements and bounded haptic-request
history checks. `validate-native14` checks an already collected file without a
game/configuration; its success is not live platform or mod-test acceptance.

Version0.3.1 adds a separate **Skyrim SE** launch path, a reproducible narrow
DevBench1.32 compatibility build, and a vendor-neutral [AI-agent kit](development/common/src/main/agent-kit/START-HERE.md).
`review-plan` critiques declared behavior coverage and priority without claiming
whole-mod or executed coverage. See [current toolchain and qualification limits](development/docs/toolchain-refresh.md).

Planning includes selected tool-preparation time in the recommendation budget;
a plan with no selected subject behavior is explicitly incomplete.

This version also includes the previously prepared [generic disposable NPC photography candidate](development/docs/photography.md):
tagged actors, keyed morph readback, owned VR camera framing, original PNG custody,
paired metadata, complete shot index/contact sheet and restoration. Its native
readback builds offline; actual render/provider qualification is still required.

The [SE locomotion observer](development/docs/se-locomotion.md) supplies raw player movement,
swimming, position and pause samples through the read-only DevBench extension
ABI. It supports the exact flat 1.7.104.0 runtime and needs in-game qualification.
The [SE gameplay aim candidate](development/docs/platform.md#aiming-the-se-gameplay-camera)
uses ordinary relative input, independent camera measurements and exact
crosshair identities for an off-axis pickup.
Do not treat these source capabilities as a ready photography platform.

A standalone Windows executor for bounded Skyrim SE and VR functional tests. It owns an
isolated MO2 profile, synthetic HMD/controller input for VR, result assertions and an
independent recovery process. No project journal, AI client, shell toolkit, or
Python third-party package is needed at runtime.

For the earlier developer-only speech experiments, see [assisted voice](development/docs/assisted-voice.md),
[voice v2](development/docs/voice-v2.md) and [the legacy operator](development/docs/voice-operator.md).
Those historical procedures do not enable player assistance in the MO2 packages.

The independently extracted build passed a complete physical-input/world/physics
scenario and restoration verification on 2026-10-04. See [validation](development/docs/validation.md)
for the exact build, measured scope, retained failures and prototype limits.

The automation adapter is maintained here as our own backend. Devkit's author
has explained that a full automation API is outside that project's planned scope;
we do not assume this adapter will disappear after upstream changes. It remains
a versioned file protocol with exclusive owner tokens, monotonic leases and
driver component acknowledgements. Protocol v2 has native harness coverage;
its separate live-game qualification is still pending. See [ownership and credits](development/docs/ownership.md).

Install the core as an MO2 mod and run the agent tools from its physical folder.
DevBench provides the in-game transport. The
[world-state provider](development/plugins/world-observer/) belongs to Autotest.
Devkit's AHK frontend is optional.
For offline NIF/TRI comparisons see the MorphBench companion in the MorphBench repository at `development/src/test/game/plugins/semantic-companion/`.

## Install optional observers

Use the [SE/VR core and Physics installation guide](development/docs/nexus.md).
[Geometry](development/docs/geometry-plugin.md) samples meshes, skinning weights,
bone transforms and optionally Havok in a single request. Havok, FSMP and CBPC
are selectable observers in the optional Physics download. Each requires the matching active core. Keep mod-specific scenarios and provider
projects in their owning repositories. Use [private test adapters](development/docs/source-tree.md#private-test-adapters) for CLAW, VRIK, Body Pouches, VRIF and Speech Broker. MorphBench owns the offline NIF/TRI checks and the FSMP frame probe.

## Write a plugin for your mod

Start with the [plugin SDK guide](development/docs/plugin-api.md). Keep your
manifest, test DLL source, fixtures and assertions in your own repository.
Use the existing declarative routes for commands. For new read-only data the
SDK generates an actor or world observer. Autotest manages Launch Queue,
startup, admission, evidence and recovery. The SE and VR core archives
contain no observer DLLs.

## Developer wheel and portable installation

Requires Windows and Python 3.11+. For a wheel:

```powershell
python -m pip install --no-deps ./skyrim_autotest-0.9.0-py3-none-any.whl
python -m skyrim_autotest init --directory C:/TestBench/config
```

For the flat game use `init --edition se --directory C:/TestBench/se`; the
default is `--edition vr`. Separate game targets need separate MO2/config/runtime
directories and Bridge ports. SE skips OpenVR acquisition/configuration and the
emulator. Follow [the standalone setup](development/docs/standalone.md)
to prepare a current SE or VR configuration. For the frozen 0.3.7 build and
its 21-step smoke, see the [historical SE setup](development/docs/se-qualified.md).

Alternatively extract the standalone developer ZIP and run its `run.py` by absolute
path from any working directory. This source kit uses an external Python
interpreter and a local driver build. For a ready-to-use virtual driver, choose
the VR download for MO2.

```powershell
python C:/Tools/skyrim-autotest/run.py init --directory C:/TestBench/config
```

Edit the external `config.json` with your own installation paths. See
[configuration](development/docs/configuration.md), [scenario contract](development/docs/scenarios.md),
[dependency acquisition](development/tools/build/dependencies.json) and the [operation notes](development/docs/operation-notes.md).
The generated physical-probe examples deliberately contain replacement fixture
names/hashes and cannot run until an authorized save pair is supplied. Calculate
SHA-256 of each `.ess` and `.skse` using your file tools, put their common stem and
hashes in the scenario, and point `fixture_dir` to their external directory.

The following physical-input installation applies to **VR**; SE uses the separate
path in [executor qualification](development/docs/executor-qualification.md).

Install licensed Skyrim VR 1.4.15, SKSEVR 2.0.12, MO2 and DevBench.
Install MO2 API Bridge and register the SKSE loader in MO2 with the executable
name `SKSE`. The qualified physical probe also requires VRIK and HIGGS and their
ordinary dependencies. For data-only tests, use `required_mods: ["DevBench"]` plus
the dependencies of the subject mod. These directory names are configurable.
Virtual headset tests require the stock OpenVR API. Native Bridge verifies the
active deployment. The legacy Root Builder route needs the stock
`openvr_api.dll` in its Backup tree.

The following commands use the standalone developer kit. Skip the build step when using the VR core installed through MO2.

```powershell
python -m skyrim_autotest --config C:/TestBench/config/config.json config-check
python -m skyrim_autotest --config C:/TestBench/config/config.json build-driver
python -m skyrim_autotest --config C:/TestBench/config/config.json preflight --profile TestProfile --restart-idle-mo2
python -m skyrim_autotest --config C:/TestBench/config/config.json run --profile TestProfile --scenario C:/TestBench/config/vr-hand-probe.json --restart-idle-mo2
python -m skyrim_autotest --config C:/TestBench/config/config.json status
```

In the standalone kit, `build-driver` requires Visual Studio desktop C++ tools. It retrieves
only exact-commit, hash-pinned source files/SDK header to `runtime/dependencies`, applies our adapter, and records
compiler, source, protocol and binary hashes. Rebuild if that source changes.
Downloads are checked by digest; no mutable-main source is used for the driver.

The optional candidate `reuse_test_profile` lifecycle keeps an already-open idle
MO2 and reuses a cached isolated profile within and between compatible series.
See [configuration](development/docs/configuration.md) for prerequisites, non-game validation
status and recovery limits. It is disabled by default pending live qualification.

## Session ownership and recovery

**Clean up after every attempt, including failures.** Follow the [agent checklist](development/docs/nexus.md#clean-up-after-every-attempt). Use the assigned work drive. Verify restoration and, on queued runs, queue closure before removing your temporary data. Report the result and space reclaimed. Do not archive runs by default.

The runner [checks new SKSE logs](development/docs/run-review.md#skse-log-cleanup) before removing the originals, including CrashLogger reports. Read `skseLogCleanup` in each attempt's `result.json`. Leave older and unverified files in place.

Preflight refuses a running game/VR session. `--restart-idle-mo2` authorizes a
restart only of the configured MO2 installation when it has no running children;
the original profile is restored and idle MO2 is reopened afterwards.
A shared Windows mutex excludes concurrent runners/recovery. Process ownership
requires executable path, creation time, PID and launch ancestry. No process is
killed solely by name or PID. PID reuse and later unrelated manual launches are
excluded from ownership.

Preserve the original files and verify SHA-256 during restoration. The runner keeps
temporary copies only for files that may change, including settings, Overwrite
and managed VR files. It removes the copies after verified restoration. Leave recovery material intact on a failed restore. The
copied profile uses local saves/settings and disables autosave. Input is leased
and automatically released after client loss. The independent guardian watches
runner/game health and phase deadlines, then recovers if the executor dies.

The run contains a durable resolved configuration (paths only, no token value),
so the guardian does not depend on the original configuration file remaining.
Keep the installed package/distribution and the runtime directory until recovery
is complete. After a reboot use `recover`; a changed config must still point at
the original runtime directory:

```powershell
python -m skyrim_autotest --config C:/TestBench/config/config.json recover
```

Check `restored:true`, `restoreErrors:[]` and `launchNoticeClosed:true` in
`result.json`. Recovery and any applicable queue closure are part of completion. Keep runtime
data and credentials out of Git.
This is not a universal filesystem sandbox: declare additional files that a mod
may overwrite before testing it. Do not install/edit mods concurrently with a run.

## Scenarios and orders

Polygon's semantic subject interface can use the executor-local
[platform backend](development/docs/platform.md). Its mapping is a candidate, requiring
operator-reviewed live qualification; no mod order selects provider versions.

Generic scenarios use DevBench tools with explicit returned-state assertions.
`tool: "driver"` is routed to our owned physical adapter, not to DevBench input
injection. Full HMD/left/right frames have bounded leases, then buttons/axes are
released. Driver status returns a separate ACK tied to the exact owned VR
process, owner, command and publication sequence. It records pose submission
and successful component updates; game consumption and physical effects require
their own observations.
Healthy-run button/axis release is checked at one-second heartbeat intervals;
short leases do not guarantee exact short-pulse timing. Driver expiry after client
loss is five seconds. Protocol v2 uses the Windows boot clock for publication age
and a driver-local monotonic clock for expiry; replaying a file cannot renew it.
A test containing only frame-publication checks cannot pass.

The built-in `vr-hand-probe` enters QASmoke, verifies both hands, spawns dynamic
non-equippable firewood, calibrates an approach, and checks exact-reference HIGGS
grab, stable one-second hold, release and continued world presence. The larger
`NearCastRadius=0.5` is a temporary fixture setting, not general grip qualification.
The Speech Broker test adapter can dismiss its exact one-button startup message.
Unrecognized dialogs stop the run. Both the hand and mobility probes can run optional
`postSteps` after passing. A direct hand probe can pass its exact spawned
reference with `{"$state":"probeObject"}` until a world transition invalidates
it. The mobility probe disposes of its grip fixture first.

Use the [executor qualification scenarios](development/docs/executor-qualification.md) for
candidate end-to-end SE and VR checks with the standalone example extension.
Their `review-draft` command checks prepared order pins and the persisted MO2
selection before dispatch and shows any separately recorded admission status.

Observation-only steps do not become success assertions. Poll only supported
read-only inspection/status. Mutations are executed once, and whole scenarios
are never automatically retried to hide failure. Direct DevBench VR injection
is retained as `--input-backend devbench` for diagnostics; its hand motion is not
qualified physical HIGGS interaction. Optional `raw_openvr.py` observations are
application-specific and cannot attest the game's scene input.

The common executor prepares initialized gameplay before dispatching any scenario:
recognized startup confirmation, optional pinned save load, declared initial cell
and verified scene/menu readiness. Orders describe the initial world via `cell`
and/or `fixture`; they do not script instrument-specific startup UI. Technical
`gameplay-ready` is distinct from factual subject-test start and results.

The recognized `CalibrationOptionMenu` in `VRPlayroom01` uses at most four
observed physical candidates: right/left Trigger, then right/left Grip. Each
candidate requires a fresh owned menu/scene check, releases in `finally`, and
waits for actual menu closure. One shared 20-second deadline bounds the sequence;
unknown dialogs, changed worlds and unrelated menus stop further input. Driver
acknowledgement is logged separately and never substitutes for closure/readiness.

The `vr-mobility-probe` diagnostic can run in a minimal Realm world without
VRIK/HIGGS: it records player movement/jump and game-accessed tracked hands,
separates physical-controller candidates from keyboard diagnostics, and attempts
vanilla inventory pickup only with an exact observed activation target. Optional
physical holding uses the existing HIGGS probe. See the scenario contract for
bounded inputs and honest unavailable/render domains.

```powershell
python -m skyrim_autotest --config C:/TestBench/config/config.json queue add --order C:/TestBench/orders/mod-test.json
python -m skyrim_autotest --config C:/TestBench/config/config.json queue next --restart-idle-mo2
python -m skyrim_autotest --config C:/TestBench/config/config.json queue list
python -m skyrim_autotest --config C:/TestBench/config/config.json queue reconcile
```

The queue is local with append-only `queue-events.jsonl` for external dashboards.
Its states are ordered -> running -> reported; explicit owner acceptance is
separate (`queue accept <id> --note <decision>`). Submission pins the scenario
hash, and changed scenarios require a new order. No journal or dashboard service
is required.


## Skyrim Launch Queue (Dashboard)

[Install Dashboard](development/docs/launch-queue-install.md) once for the shared Windows user if you need to coordinate launches. The installed core detects it from files only. With Dashboard present, a run obtains one turn and holds it through restoration. A queue error never switches to a direct start. Without Dashboard, a managed run launches directly after normal host checks. Reserve manually only for external sessions.

## Build and checks

See the [development backlog](development/docs/backlog.md) for planned work, including Vortex support.

See [release packaging](development/docs/source-tree.md) for the two Windows MO2 builds.

```powershell
python -B development/tools/run_tests.py
python development/tools/build_distribution.py --output C:/TestBench/distribution
```

The stdlib builder emits a portable ZIP, installable wheel and SHA-256 manifest
outside the checkout. Fresh extraction and wheel installation checks are in
[validation](development/docs/validation.md). Source contains no third-party binaries,
programs, archives, source headers, saves or tokens. `dependencies.json` records
how to reacquire dependencies and honestly leaves unknown hashes unset.

The portable source also includes our native fixture integration and its
external-build recipes; the wheel provides the runtime clients and docs.
See [runtime fixtures](development/docs/runtime-fixtures.md) and
[effective subject state](development/docs/subject-state-provider.md) for the new opt-in
candidates and required live qualification. Structural support for a scenario
is not evidence that its gameplay assertions passed.

Fault injection is available only for deliberate recovery acceptance:
`run ... --fault after-setup`, `after-ready` or `while-held`. These runs are
expected to fail; guardian logs and verified restoration are their acceptance
criteria. They are not part of a normal mod test.

Reliable visual capture requires a registered DevBench capture provider. An
unavailable/black capture must never pass a visual test. Physics assertions need
an actual physics data provider and available quality/phase metadata; reference
or bone position alone does not prove a contact or a solver result.

## Development assistance

Developed with assistance from [Codex (OpenAI)](https://github.com/codex).

### Build the four Nexus archives

Use a newly built developer distribution, the trusted manifest hash, the pinned SE Wait build with its license files, the pinned readers in the se and vr folders, and eight verified Physics plugin inputs. Each core targets one runtime. The Physics installer shares byte-identical files across editions.

```powershell
python -I -B -X utf8 development/tools/build/build_nexus.py --distribution $distribution --manifest-sha256 $manifestHash --se-wait-dir $seWait --world-dir $nativeReaders --observers $observerArchives --output $freshDirectory
Expand-Archive "$freshDirectory\Skyrim-Launch-Queue-*.zip" $setup
python -I -B -X utf8 development/dashboard/src/test/check_install.py $setup
```
