> Historical reference. For current commands see the [native guide](../native-actions.md).

# Build an Autotest plugin for your mod

An agent working on a mod owns its tests. Keep the plugin project, contracts,
fixtures, assertions and build recipe in that mod's repository. Use an external
build directory for binaries, local paths, manifests and reports. The SDK works
from the `development` directory of a checkout or the root of a full portable
developer kit. The wheel and the two MO2 runtime archives omit these optional
sources.

## What belongs in the core

Keep launch ownership, queue admission, edition startup, deadlines, world
identity, the DevBench transport, fixture guards, evidence and restoration
shared. Rare recovery paths stay here because every mod relies on them even
when a run succeeds. The Launch Queue installer remains separate. Keep
installation choices, physics semantics, model-specific fixtures and assertions
with their consuming mods. Enable only the observers a test needs. SKSE loads
enabled DLLs on startup, even when the scenario requests no snapshots.
See [private test adapters](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/source-tree.md#private-test-adapters) for the separate
CLAW, VRIK, Body Slots, Speech Broker and MorphBench sources. MO2 Bridge is a host
dependency. Keep its management routes outside the SKSE observer API.

We counted each operation at most once per restored, passing run, including
startup. The sample contains ten SE and ten VR runs from 2026-12-25 before
13:54 local time, thirteen Autotest qualification runs and seven MorphBench
runs. This is a local design sample, biased toward physics and integration
tests. A low count alone is never a reason to drop functionality.

| Observed use | Runs | Decision |
| --- | ---: | --- |
| MO2, SKSE, guardian, DevBench readiness, scene/state, Papyrus, menu, game exit and restoration | 20/20 each | Share lifecycle and general tools. |
| Original save comparison | 15/20 | Keep the safeguard in the executor. |
| Input, VR driver, semantic platform operations | 13, 10, 9 | Share common actions. Activate edition-specific input only where applicable. |
| Native world reads, interactive hold | 7, 6 | Keep both opt-in. Share the session protocol. |
| Separate Havok geometry read | 4/20 | Keep geometry and solver-specific code in external plugins. |

A second sample on December 26 counted declared steps in 170 archived
scenarios from six products, including failed runs and repeated controls.
It measures demand for an interface, not success or time spent. Each scenario
contributes at most one count per row.

| Interface | Scenarios | Owner |
| --- | ---: | --- |
| Scene read | 170 | Core |
| Papyrus | 129 | Core |
| Extension invocation | 128 | Core dispatch, plugin-owned measurements |
| Input | 79 | Core with edition-specific backends |
| Platform operations | 73 | Core with explicit test adapters |
| FSMP, CBPC, Geometry and Havok | 84, 42, 37, 27 | Independently enabled public observers |
| Lighting pass | 25 | Optional Geometry experiment |
| VRIF player slots | 17 | VRIF test observer |

The publisher of the observed data owns its interpretation. For example,
AutotestHiggs records hands and references. A VRIF test selects the moving
target, checks its private slot assignment and judges the outcome. A missing
quantity or lost callback never establishes that an item was stored.

For a new feature, first check whether existing tools already express it.
A change needed to protect all runs belongs in the executor. A change that
requires knowledge of one mod's nodes, commands, data files or solver ABI
belongs in its repository. Promote a shared primitive only when independent
consumers need the same contract.

## Shared mesh observations

Use [Geometry](geometry-plugin.md) for actor mesh inventory, topology, vertex
samples, bone transforms and an optional synchronous Havok read. The consumer
owns reference assets, sample indices, fixture identities, pose controls and
acceptance criteria. The separate lighting-pass experiment has a narrower
evidence contract. The run counts above predate both implementations.

## Choose the smallest integration

| Need | Implementation |
| --- | --- |
| Run existing Autotest tools | Supply a scenario. No new plugin is required. |
| Call your mod's Papyrus commands or request a disposable actor | Declare `native-binding` or `fixture-npc` in the [test extension ABI](test-extension-abi.md). The operator approves exact native bindings and effects. |
| Read extra native state | Build a separate observer with this SDK. Choose `actor` for one loaded actor or `world` for a global sample. |
| Analyze files after a run | Run a separate offline tool such as the Morphbench companion in MorphBench under `development/src/test/game/plugins/semantic-companion`. |

Discovery reads JSON only under SKSE/AutotestPlugins in enabled profile
mods at connection or in explicitly required mods at config load. There is
no third-party Python entry point, command execution or auto-installation. Only declared manifests participate in the run. A DLL is
native code in the game process. Review its source and provenance before staging
it. Pinning checks identity and does not sandbox a DLL. A manifest cannot
schedule a game launch or bypass restoration.

## Create the project

Use Windows x64, Python 3.11 or later and an x64 Native Tools shell. Start
PowerShell in the directory containing `plugin-sdk`. Select new output paths.

```powershell
$sdk = (Resolve-Path .\plugin-sdk\plugin.py).Path
$mod = 'D:\MyMod\development\autotest'
$work = 'D:\TestBuilds\MyMod\probe-001'
python -I -B $sdk init $mod --id my-mod.position --name MyModPosition
```

This creates `plugin.json` and `src/main/Plugin.cpp`. The default example
returns the actor's root translation as `position` in game units. To observe
a global value instead, start a separate project with `--scope world`.
The world example returns the current player cell without an actor target.

Edit the declaration and source together. Use a unique lowercase dotted ID,
a unique lowercase `provider` with underscores, an ASCII DLL stem `name`,
a three-part `version`, `author`, `editions` and `resultTypes`. Two IDs can
normalize to the same provider name. Choose distinct names before composing
the plugins. Use `requires` for required lowercase solver DLL basenames.
Each result path must exist with the declared type on every successful read,
including a first read that only arms an observation window. Declare a status
field for optional data. Leave unknown values null and keep empty collections
distinct from unavailability.

### Native API 1

Include `AutotestPlugin.h` and register one class with `AUTOTEST_PLUGIN(MyObserver)`.
The class implements one of these static callbacks.

```cpp
using namespace autotest::plugin;
// Actor scope
static const char* Read(Json& payload, const ActorView& view);
// Actor scope with a selection schema in plugin.json
static const char* Read(Json& payload, const ActorView& view, const Json& selection);
// World scope
static const char* Read(Json& payload);
```

Use `selection` in an actor plugin declaration to describe a bounded object
with `additionalProperties: false`. See [the Geometry declaration](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/plugins/geometry/plugin.json).
The SDK adds an optional `selection` to `sample`. The three-argument callback
receives JSON null when omitted. Validate keys, ranges, uniqueness and cross-field
constraints again in native code before inspecting the scene. The executor
checks the declared schema. Existing two-argument actor observers reject the
extra field. Rebuild with the matching generated header when changing schemas.

Return `nullptr` on success or a stable error code on failure. Supply a JSON
object with only your own fields. `ActorView` gives the current actor,
third-person root, attached cell, runtime handle and lifecycle epoch. Copy
values during the call. Never keep game pointers, dereference callback-owned
objects after delivery or join two actors by bone name alone. An additional
first-person read must establish its own root and identity. Use
`MonotonicNs()` and `Frame()` to stamp producer callbacks. Zero means the
renderer counter is unavailable. A renderer frame can span several solver steps.

The optional static callbacks are `Describe(Json& domains)` for capability
metadata, `OnMessage(const Message&)` for explicit registration and `Reset()`
for lifecycle invalidation. Hooks must be bounded and exception safe. Avoid
holding a game thread while waiting on a producer. Keep collectors dormant or
cheap outside requested observations. Invalidate data when the process,
world, actor handle, cell or relevant root changes.

The SDK supplies SKSE registration, the DevBench `inspect` provider, native
startup and load checks, task scheduling, the sample nonce, process identity
and monotonic sample sequence. It supplies `actor.form`, `actor.runtimeHandle`
and `actor.cell` for actor reads. `producerFrame` is null if the renderer
counter is unavailable or changes during the read. Do not write the envelope.
For more complex observation and timing contracts see
[test extension observations](test-extension-observations.md).

## Build and prepare

Current sessions require **DevBench 1.44.0 or later**. Historical in-game tests used 1.43.0.
Use the [DevBench 1.44.0 API](https://github.com/alandtse/devbench/tree/v1.44.0/include)
and the [standalone build recipe](owned-snapshot-example.md#acquire-the-sdk-and-build)
for the matching CommonLib sources, package pins and x64 libraries. See
[native dependencies](native-dependencies.md) for source and license checks.
The runtime guards cover desktop SE 1.7.104.0 and VR 1.4.15.0 with the
documented SKSEVR interface. Other executables need independent qualification.

Create a local toolchain JSON file. Replace each example path with the absolute
path of the corresponding input in your build. `devbench` is the directory
containing `lib/commonlibsse-ng`. Set `devbenchApi` to the verified API
directory when using a separate checkout for CommonLib. It defaults to the
`include` directory under `devbench`. Use release
libraries with the dynamic MSVC runtime. The tested compiler supports
`/std:c++23preview`. Include directories must expose the headers as in the
standalone build.

```json
{
  "devbench": "D:/TestBuilds/sdk",
  "devbenchApi": "D:/TestBuilds/sdk/include",
  "includes": [
    "D:/deps/nlohmann_json/include",
    "D:/deps/directxmath/include/directxmath",
    "D:/deps/directxtk/include",
    "D:/deps/spdlog/include",
    "D:/deps/rapidcsv/include",
    "D:/deps/simpleini/include",
    "D:/deps/xbyak/include"
  ],
  "libraries": [
    "D:/TestBuilds/example/build/windows/x64/releasedbg/commonlibsse-ng.lib",
    "D:/deps/directxtk/lib/DirectXTK.lib",
    "D:/deps/spdlog/lib/spdlog.lib"
  ],
  "defines": []
}
```

```powershell
$tc = 'D:\TestBuilds\toolchain.json'
python -I -B $sdk build $mod --toolchain $tc --output "$work\build"
if ($LASTEXITCODE) { throw 'Build failed' }
$dll = "$work\build\MyModPosition.dll"
python -I -B $sdk prepare $mod --edition se --target 0x14 --dll $dll --output "$work\se"
if ($LASTEXITCODE) { throw 'SE preparation failed' }
python -I -B $sdk prepare $mod --edition vr --target 0x14 --dll $dll --output "$work\vr"
if ($LASTEXITCODE) { throw 'VR preparation failed' }
```

Remove `--target` for world plugins. For an actor use the loaded reference
FormID, never a base ID or bare plugin-local ID. The default is player `0x14`.
Use one `--module D:\path\name.dll` per required external module during
preparation. This adds a SHA-256 condition to the manifest. It does not stage
that dependency. If the project supplies native controls at `src/test/test.cpp`,
pass `--test` to `build` to compile and run them before building the DLL.

Use a new output directory for each build. The MSVC link step uses `/Brepro`
and the ZIP writer uses fixed metadata. Compare hashes only for matching inputs,
including tools, dependencies and notices. Changes to the declaration invalidate
the old binary's descriptor. After changing source, rebuild and regenerate both
edition packets. Keep generated manifests and their pins together.

## Use one or more plugins

**Recommended installation.** Package the prepared directory for each edition:

```powershell
foreach ($edition in 'se','vr') {
    python -I -B $sdk package "$work/$edition" --output "$work/MyModPosition-$edition.zip"
    if ($LASTEXITCODE) { throw 'Packaging failed' }
}
```

Include notices via `--notices DIR` (NOTICE.md and licenses/). The packager
checks the DLL and its destination against the prepared fragment and manifest.
Existing archives are preserved. Ship the
scenario separately with the test project. Install the ZIP as described in
[nexus.md](nexus.md). Each package supplies SKSE/Plugins/NAME.dll and
SKSE/AutotestPlugins/ID.EDITION.json. The latter is a read-only API 1
manifest, never an executable host script. Activation is through MO2.
A bare DLL without metadata does not advertise a callable operation.
For a mod-specific renderer probe, collect draw/pass/eye identity at the
source. A scene snapshot or simulation frame alone cannot establish those.

**Alternative for local development only.** Skip the mod installation when
staging a temporary build. Never combine both paths for one DLL.

1. Start from a private, already configured Autotest test profile. Check that
   the fragment's `game_edition` matches. Append the two lists in
   `config-fragment.json` to the respective `test_extensions` and `staged_plugins`
   lists of your private run configuration. Preserve the other entries.
   Remove any previous version of the same manifest and DLL destination from
   that copy. Use a single matching copy of every required external module.
2. Insert the selected `scenario.json` steps after world readiness in your
   own scenario. Retain that scenario's cell, startup method and restoration
   policy. The generated examples assume QASmoke for SE and a preconfigured
   RealmLorkhan new game for VR. Set the appropriate actor and expected
   identity for each read. Add an assertion that can actually fail for the
   behavior under test. A passing transport example proves only a read.
3. Validate with `autotest_check` or `config-check`. With [Dashboard](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/launch-queue-install.md)
   installed, starting the run requests a turn. Without it, the runner launches
   directly. Never reserve a second ticket for a managed run.
4. Inspect `result`, `restored` and, on queued runs, `launchNoticeClosed`.
   Review the archived `step-*.json`, `test-extensions`, module identities and
   game logs. A failed or uncertain action needs diagnosis before any retry.

```powershell
$at = 'D:\MyStand\mods\Skyrim Autotest SE\SKSE\SkyrimAutotest\run.py'
$cfg = "$work\private-config.json"
$plan = "$work\private-scenario.json"
python -I -B -X utf8 $at --config $cfg config-check --scenario $plan
if ($LASTEXITCODE) { throw 'Invalid inputs' }
python -I -B -X utf8 $at --config $cfg run --json --requester 'MyMod' --profile 'My private test profile' --scenario $plan --launch-attempts 1
```

## Read the plugin from a live agent

Use the executor from this developer kit for both terminals. Previously
installed 0.4.0 packages may only support the scenario route.
[Connect in agent mode](nexus.md#live-agent) and edit the **new private
configuration** before running `config-check`. Keep its generated channel
path, `sourceId` and bounded duration. For a read-only stand set
`interactive_session.allowedTools` to `["inspect","test-extension"]`.
Use the unpaired `operator.actions` channel. This tool is unavailable with
`agentInput` or the paired [player assistance mode](player-dialogue.md).

Keep an initial successful `test-extension` read in the scenario's `steps`
list. Wait for `interactive-ready` after the planned steps complete. Set
`$run` to this run's exact directory. In the second terminal, write a
UTF-8 request file for the **zero-based** position of the read in `steps`.
For example, use 4 only if the fifth step is the intended snapshot.

```json
{"schemaVersion":1,"operation":"tool","tool":"test-extension","args":{"step":4},"timeoutSeconds":15}
```

```powershell
& $at act --run-directory $run --id sample-1 --request "$work\read.json" --wait 18
# After checking completion, request a fresh sample.
& $at act --run-directory $run --id sample-2 --request "$work\read.json" --wait 18
& $at finish-interactive --run-directory $run
```

The template freezes the plugin, DLLs and target for the same run, process
and world. Only an already returned `owned-snapshot-v2` read without an effect
witness is eligible. Commands cannot retarget the read, load code or invoke
a mutation. Each new command requests a single snapshot. Check the result
yourself, including status and freshness. Scenario assertion and polling
rules are not repeated. For `result-recorded` verify the file path under
`$run\interactive-results` and SHA-256 from the receipt before reading it.

An exact retry with the same ID returns the original command record. Never
convert an uncertain result into a new command. On completion wait for the
managed process to report restoration and release of the queue.

For real examples and interpretation limits see [physics plugins](physics-plugins.md).
Run `python -I -B tools/run_tests.py plugin-sdk` from the developer kit to
check the generator without starting MO2 or the game.
