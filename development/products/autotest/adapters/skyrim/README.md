# Skyrim Autotest world-state provider

The 0.11.0 builds link the independent C++ [action library](../../core)
through SkyrimGame and a separate DevBench transport. Both editions report
the same version. The optional observer extension remains read-only. The
separate autotest tool checks a native Queue launch grant and verifies
explicit write permission before mutations. Legacy Python binary pins below
describe older packages only.

The [interaction checks](../../../../docs/interaction-tests.md) use DevBench
1.46.0 and Queue 0.7.0. The stock VR editor and the RaceMenu VR 2 exit
diagnostic have separate results. The test prompt DLL is an optional
fixture outside the player packages.

This directory contains an internal SKSE provider for Skyrim Autotest. Its
module name and DevBench ABI stay stable for existing tests. The source and
history were integrated from commit `22d20970531389662f9083a04336ab1e8e16fa78`.
Run the build and contract tests below from this directory. Test clients use
Autotest to launch the game, select the edition and inspect the world.

Both targets use the same bounded SKSE task queue, schema generator and
lifecycle checks. Edition adapters own the VR layouts and the SE provider
hooks. The reader requires DevBench 1.44.0 or later for registration and
publishes no observation if the world changes while a task is running.
The native test executable accepts `--schemas`. Each build records the
canonical input schema digest for comparison with `world_state.BUILDS`
before packaging. A successful contract test does not verify a game build.

The 0.9.0 candidate builds 0.4.0-se with CommonLibSSE-NG. Use SKSE and Address
Library matching the executable. References, nodes and actors use the shared
reader. SKEE and OBody are advertised only on 1.7.104.0. Check capabilities
and individual results. The historical SE104 build option selects the flat
source set, not the detected version. Older builds still need live tests.

The 0.7.0 tree builds the SE reader `0.3.2-se104` and VR reader `0.2.7`.
Both use the pinned DevBench 1.44.0 API and share lifecycle and snapshot code.
Follow the [rebuild guide](../../../../docs/native-dependencies.md) for exact inputs.
Earlier in-game checks below describe the stated builds only.

### Earlier capability changes

The **0.3.1-se104 source candidate** adds direct read-only SKEE aggregates,
zero-preserving morph presence/key observations, bounded OBody native callback
receipts and assignment reads, plus sampled NPC sex/race/weight and 3D-root
identity. These new domains are **not game-qualified**. See
[SE observations](../../../../docs/skyrim/se-observations.md), [SKEE](../../../../docs/skyrim/skee-observation.md),
[OBody](../../../../docs/skyrim/obody-observation.md) and [CBPC limitations](../../../../docs/skyrim/cbpc-observation.md).
It is not a replacement for the earlier exact build's retained qualification.

The separate **0.3.0-se104** variant supports Skyrim SE1.7.104.0 reference and
node observations using the modern SDK. See [SE build and contract](../../../../docs/skyrim/se104.md).
It excludes VR picking, actor inventory state, physics and rendered images.
The original VR0.2.6 target and its dependencies remain separate.
The exact SE104 build completed a real14-check reference/node and actor-consumer
qualification; the verified scope and limits are recorded in that document.

The 0.2.6 source candidate adds optional `actorState:true` to reference snapshots:
actual actor life/restraint/knock state, worn inventory forms and left/right
equipped forms. Reference scale percent is read from the typed native runtime
field (asserted relative offset8; VR reference offset0x90), independently of
GetScale/effective actor height. Both raw reference percent and effective scale
are retained; a reference1 may have effective scale1.03 without a failed mutation.
It uses noInit inventory reads, bounds returned entries to256 and
reports unavailable for nonactors/oversize inventory. Map construction still
depends on the engine inventory size. Fixed-duration passive physics captures
are described in [physics](../../../../docs/skyrim/physics.md). These additions require separate
live qualification before replacing any verified installed build.

A read-only Skyrim observer with separate VR and exact SE104 targets. One DevBench request copies
selected reference and skeleton-node state in one SKSE main-thread task. The
result identifies the session, world-load generation, sample, producing frame,
phase and units. Missing objects/nodes are explicit unavailable results.

The provider has no controller or launch responsibilities.
Mods under test receive ordinary input and require no changes.

## VR requirements

- Skyrim VR 1.4.15 and SKSEVR 2.0.12; this plugin refuses other game runtimes.
- DevBench 1.44.0 or later. The native reader requires build 14400 before registration.
- VR Address Library required by CommonLibSSE-NG; use the existing installed
  VR address database for this game version.
- Microsoft Visual Studio Desktop C++ tools, CMake >=3.24, Git and Python3.11+.

External dependencies are downloaded into the **external build directory**, never
vendored into this repository. Pins and build instructions are in
[dependencies.json](dependencies.json). Game saves, credentials, logs, traces,
downloaded sources and DLL/build outputs belong outside Git.

## VR build

```powershell
python ../../../../tools/skyrim/build.py --build-dir <external-build-directory>
```

The build tool discovers Visual Studio's bundled CMake if needed. For a verified
existing CommonLibSSE-NG3.7.0 build, pass `--dependency-cache <external _deps>`;
the builder checks its Git commits and working trees. The local libraries remain developer inputs. Default clean builds fetch hash-checked archives
of the exact dependency commits, without copying them into this repository.
Use an empty build directory for changing the dependency mode. Build outputs are
in `<build-dir>/Release` and the installable DLL is `SkyrimWorldObserver.dll`.

For an offline VR build, pass `--source-archive-cache` pointing to the five
`<name>-<tag>.tar.gz` archives from [dependencies.json](dependencies.json).
Both editions accept `--devbench-api-cache` with `DevBenchAPI.h`, `DevBenchAPI.cpp`,
`COPYING` and `COPYING.LESSER` from the same [DevBench pin](../../../../tools/build/dependencies.json).
The SE builder also accepts `--provider-api-cache` containing the two exact files
from [se-dependencies.json](se-dependencies.json). Build in a new directory
to keep earlier CMake overrides and binary outputs out of the receipt.
See [native dependencies](../../../../docs/native-dependencies.md) for the full setup.
Run `python -B -m unittest discover -s tests` to exercise the Python tools.
Pass the verified DLL to the Autotest package build. The console trace client
below is for internal protocol diagnostics and writes only to the requested file.

## Query

Find the running host from DevBench runtime.json. No token or fixed port is
stored in this repository.

```json
{"kind":"world_observer","refs":["0x14"],"nodes":[
  {"ref":"0x14","name":"NPC R Hand [RHnd]","firstPerson":true},
  {"ref":"0x14","name":"NPC R Hand [RHnd]","firstPerson":false}
]}
```

POST this to `/api/tool/inspect`; use `action:"capabilities"` for discovery.
Alternatively `python ../../../../tools/skyrim/observe.py --runtime <runtime.json> --query ../../../../docs/skyrim/examples/player.json`
prints one snapshot. Add `--output <outside-repo.jsonl> --duration 5 --interval .2`
for a bounded trace. Recording never overwrites a file, reports missed scheduling
intervals and refuses mixed game sessions. It is sampled telemetry, not proof of
unobserved transitions between samples.

## Contract and limits

[docs/contract.md](../../../../docs/skyrim/contract.md) describes bounds and quality. Reads are
consistent within one main-thread task; **physics and renderer are not frozen or
synchronized**. Raw addresses are not exported. Scene transforms are engine units
and must not be confused with OpenVR metres. Version0.2.0 adds optional
read-locked rigid-body velocities/status and passive Havok contact callbacks;
see [docs/physics.md](../../../../docs/skyrim/physics.md). Contacts identify their callback phase
and do not prove final solver acceptance or absence of collisions. Render pixels
remain unavailable. No synthetic interaction or arbitrary script/memory access exists.

Queued requests are abandoned after their deadline. An already-started read may
finish after the client times out; its outcome is not reported as success. Loading
interrupts generation continuity. World-load messages are emitted through the
existing DevBench event bus, whose retention is managed by the host.

Our source is MIT licensed. Dependencies keep their respective upstream licenses.
This repository publishes source, not a redistributed third-party package.
Before distributing a compiled DLL, include notices for pinned CommonLibSSE-NG,
fmt, spdlog, nlohmann/json, rapidcsv and the MIT DevBench integration glue. Rapidcsv
uses BSD-3-Clause; the other listed pins use MIT/MIT-style notices.

## Verification

`ctest --test-dir <build-dir> -C Release --output-on-failure` checks request bounds,
invalid identifiers, timeout cancellation, stale generations, transform data,
physics subscription leases/epochs, contact-ring gaps and native lock validation.
`python -m unittest discover -s tests -p "test_*.py"` checks trace safety and loss
accounting. Compilation does not replace the separate live qualification reported
in the project journal; see [docs/validation.md](../../../../docs/skyrim/validation.md).
