# Native dependencies and rebuilds

## Autotest 0.10.0 and Queue 0.7.0

Use [the native installation guide](native-actions.md) for these packages.
Each game ZIP installs one SKSE plugin under `SKSE/Plugins`. VR also carries
the virtual driver outside the plugin directory. A controller must activate
and restore it explicitly. Neither package contains a Python client or the
legacy SE wait plugin. Queue is a separate x64 program using Windows SQLite.
See [the build procedure](native-preview-acceptance.md#build) for the exact
offline dependencies and [the migration notes](release-0.10.0.md) before upgrading.

The game builds use the pinned 1.44.0 DevBench API kit documented below.
The corresponding integration tests run against the [DevBench 1.46.0 host](https://www.nexusmods.com/skyrimspecialedition/mods/181326).
Use separate output directories outside the repository, MO2 and game roots.

## Legacy packages only (Autotest 0.9.0, Queue 0.6.0, Physics 0.7.1)

The SE/AE and VR downloads contain ready-to-use Windows x64 binaries. Running
them requires no compiler. Install the Skyrim edition of [DevBench 1.44.0 or
newer](https://www.nexusmods.com/skyrimspecialedition/mods/181326) as its own
MO2 mod. Launch Queue runs under the external Python interpreter.

The paths below refer to the `development` directory in the
[Skyrim Autotest repository](https://github.com/Vhodnoylogin/skyrim-autotest).
Use the revision matching the archive. Keep all dependency checkouts, compilers'
working directories and build products outside the source tree and MO2.

### Legacy archive contents

| Archive | Native component and purpose | Authoritative inputs |
| --- | --- | --- |
| SE/AE | Private world reader for the supported desktop build. Private `AutotestSEWait.dll` for native game-time waits. | `plugins/world-observer/se-dependencies.json`, `tools/build/dependencies.json` under `seGameWait` and `tools/native/build_se_wait.py` |
| VR | Private world reader. Private `virtual-vr/bin/win64/driver_null.dll`, driver manifest and default settings for a virtual headset and two controllers. | `plugins/world-observer/dependencies.json`, `tools/build/dependencies.json` under `driver`, `common/src/main/skyrim_autotest/driver_sources.json` and `vr_driver.py` |
| Physics | Optional Geometry, Havok, CBPC and FSMP observers. CBPC and Faster HDT-SMP themselves are external. | `plugins/*/plugin.json`, `tools/native/sdk-lock.json` and the per-edition archive hashes in `tools/build/nexus_fomod.py` |
| Launch Queue | No native payload. | `tools/build/dependencies.json` under `launchQueue` |

The core keeps its DLLs in `SKSE/SkyrimAutotest`. Enabling the core alone cannot
install an OpenVR replacement in the game root or load a private helper as a
regular SKSE plugin. A managed run stages only the files required for the test,
checks the winning files and restores the originals. Physics installs real SKSE
plugins. Enable the selected observers in the test profile.

## DevBench host and C++ API

The `devbench` entry of `tools/build/dependencies.json` records the Nexus file,
archive and DLL digests, upstream commit and four exact SDK file hashes.
The [1.44.0 source](https://github.com/alandtse/devbench/tree/6d8be08e49bfa2c515b90d069594499952a6fa68/include)
is a separate build input. Copy `DevBenchAPI.h`, `DevBenchAPI.cpp`, `COPYING`
and `COPYING.LESSER` without line-ending conversion into one cache directory.
Both world builds and the Physics build check all four files. The archives include
those files as plain text in `licenses/devbench`, with the upstream notices.
The runtime host is discovered by process and version, then checked for the
capabilities used by each scenario.

* The [1.36 header](https://github.com/alandtse/devbench/blob/cb0c0a9898f656e6df9697570026e7ef2705c44f/include/DevBenchAPI.h)
  exposed nine virtual methods. Their order, signatures, dispatch ID and JSON
  callbacks are unchanged in 1.44.0. `RegisterProbe` and `UnregisterProbe`
  were appended in 1.42 for bounded per-frame scalar recordings. An aggregate
  scalar does not establish reference identity or the lifecycle of a snapshot.
* `DevBenchMainThreadApi` uses a separate request. Its presence on Skyrim
  does not establish thread confinement. Autotest keeps its independent checks
  on callback thread, deadline and lifecycle. A missing observation cannot pass.
* `common/src/main/native/observation/DevBenchHost.h` includes the game headers
  explicitly because the new DevBench header is game-neutral. The host must
  report `GetBuildNumber() >= 14400`. `IDevBenchInterface001` remains revision 001.
  The build selects the Skyrim implementation of the cross-plugin API.

## VR adapter

The adapter builds a credited fork of the [SkyrimVR Devkit source](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/tree/0ce091e25dc908c62867c9f27f12d623a9485f4b)
with [ar-zadeh's emulator](https://github.com/ar-zadeh/VR-Emulator-Driver)
as its upstream lineage. The [repository license](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/blob/0ce091e25dc908c62867c9f27f12d623a9485f4b/LICENSE.txt)
is BSD-3-Clause. Keep both notices in `licenses/virtual-vr/`. No AHK frontend
or stock DLL is shipped. The adapter replaces both device frame handlers,
so the upstream desktop input loop is never started. It uses the [Valve OpenVR driver header](https://github.com/ValveSoftware/openvr/blob/v1.26.7/headers/openvr_driver.h).
`build_driver.py` verifies individual source files, adds the Autotest protocol,
builds the DLL, and checks its receipt. The upstream binary is never substituted
for the adapter. See `docs/driver-protocol.md` for ownership, button masks,
expiry and acknowledgement. A driver acknowledgement and a pose read in the
game are separate observations.

Both a bundled run and a standalone file-driver run stage the same three
paths. The standalone route verifies the Devkit archive and its x64 DLL, then
reads the two pinned settings from that archive. It writes the locally built
adapter directly. The legacy Devkit backend still uses the upstream tree.
Recovery can identify an interrupted two-step installation from an earlier
version only with the original pinned archive and no launch or input intent.

Review on 2026-12-30 found two upstream changes worth tracking.

* [Devkit 2.0.2](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/releases/tag/Release_v2.0.2)
  ships the same manifest and default settings. Its keyboard controls do not
  implement our independent per-hand commands or command acknowledgements.
* [OpenVR 2.18.4](https://github.com/ValveSoftware/openvr/releases/tag/v2.18.4)
  changes the display component from 002 to 003 and the driver input interface
  from 003 to 005. A compile against the new header reports a missing
  `ComputeInverseDistortion` implementation. Keep the 1.26.7 SDK for protocol 2.
  A migration needs display and input negotiation plus headset, hand, timeout
  and restoration tests. A compiler-only probe cannot establish those results.

## Physics and world readers

| Input | Pin, use and upgrade decision from 2026-12-30 |
| --- | --- |
| [CommonLib for Physics](https://github.com/alandtse/CommonLibSSE-NG/tree/abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7) | DevBench 1.36 and 1.44 pin the same 8.3.0 submodule and [OpenVR headers](https://github.com/ValveSoftware/openvr/tree/60eb187801956ad277f1cae6680e3a410ee0873b). [22.6.0](https://github.com/alandtse/CommonLibSSE-NG/releases/tag/v22.6.0) adds game bindings. Switching game layouts requires rebuilding the whole static SDK and testing each runtime. |
| [SE CommonLib fork](https://github.com/Vhodnoylogin/CommonLibSSE-NG) | `a898f46` for SE wait. The SE reader uses `0c95630`, which preserves object array pointers. These builds have distinct flags and inputs. Never substitute a library from another target. |
| [VR reader CommonLib](https://github.com/CharmedBaryon/CommonLibSSE-NG/releases/tag/v3.7.0) | This repository's 3.7.0 release handles the VR reader. Use its five archive digests in `plugins/world-observer/dependencies.json`. |
| [OBody 5.3.3](https://github.com/Aietos/OBody-NG/releases/tag/5.3.3) and [SKEE](https://github.com/expired6978/SKSE64Plugins/tree/9ebcb733e17be695f994cd2e9cc383043446bc02/skee64) | Only the SE reader compiles against their headers. OBody v1 provides the assignment getter and callbacks. Keep the explicit v1 request. Later slots control a menu, preview selection and a hotkey. The SKEE header was byte-identical at `479ecab`. |
| [CLAW bridge](https://github.com/Vhodnoylogin/claw/tree/e8bc795b3510d3bd84f7825b10b2a8769166f866/development/claw/src/cpp/stock-fsmp), [FSMP API](https://github.com/DaymareOn/hdtSMP64/blob/2215ec3ba09adf0843a3291ed0437a6ca6d385e2/src/PluginAPI.h) and [Bullet](https://github.com/bulletphysics/bullet3/releases/tag/3.25) | Use the ownership header, route pins and patched 3.25 header set from the bridge's `BUILD-RECIPE.json` and `BULLET-HEADERS.json`. FSMP 4.1.1 reports plugin API 2.0.0 and Bullet 3.24.0. [Development API 2.3.0](https://github.com/DaymareOn/hdtSMP64/blob/30e86530ec6dade4e923c2b2381fe54c53105174/src/PluginAPI.h) adds frame and shutdown listeners, grip and owner services. Existing pre/post-step and layout checks stay exact until a separate qualification. |
| [Detours 4.0.1](https://github.com/microsoft/Detours/releases/tag/v4.0.1) | Optional VR original-frame example only. No Detours dependency in either core. |

The CommonLib builds also depend on the packages below. Use the versions in the
matching SDK lock. The newer releases are candidates for rebuilding the whole
toolchain, especially when formatting, logging or vector layouts affect the ABI.

| Family | Selected builds | Upstream versions reviewed |
| --- | --- | --- |
| Text and logging | VR world 11.0.2 / 1.15.0, wait 12.2.0 / 1.17.0, Physics and SE world use spdlog 1.16.0 with standard formatting | [fmt 12.2.1](https://github.com/fmtlib/fmt/releases/tag/12.2.1), [spdlog 1.17.0](https://github.com/gabime/spdlog/releases/tag/v1.17.0) |
| JSON, CSV and INI | VR world 3.11.3 and 8.99, modern SDKs 3.12.0 and 8.92 with SimpleIni 4.25 or 4.27 | [JSON 3.12.0](https://github.com/nlohmann/json/releases/tag/v3.12.0), [rapidcsv 9.09](https://github.com/d99kris/rapidcsv/releases/tag/v9.09), [SimpleIni 4.28](https://github.com/brofield/simpleini/releases/tag/v4.28) |
| Math, textures, code generation | Physics and SE world use 2024.02, 24.2.0 and 7.06. The wait prefix has its own header and library hashes. | [DirectXMath June 2026](https://github.com/microsoft/DirectXMath/releases/tag/jun2026), [DirectXTK December 2026](https://github.com/microsoft/DirectXTK/releases/tag/dec2026), [Xbyak 7.49](https://github.com/herumi/xbyak/tree/v7.49) |

## Rebuild from the repository

Use an x64 MSVC developer shell with the Windows SDK, CMake 3.24+ and Python
3.11+. Run these commands at the repository root. The paths below stand for
fresh external directories. The generated receipts keep local paths and
must stay out of the archives.

The 0.7.0 Windows build uses MSVC 19.51.36256 (tools 14.51.36231) and SDK
10.0.26100.0. Use clean directories. The reader and Physics compilers trim
local project and build paths from source-location diagnostics. A pinned
CommonLib static library may retain its own `IDDB.h` and `Interfaces.h` source
paths in diagnostic strings. Those strings are not file dependencies.
The Physics recipe adds `/Os` after `/O2`. With `/O2` alone, repeated compiles of
the same translation unit sometimes emitted different instructions in standard
library formatting code. Compare each packaged DLL and ZIP by SHA-256 even
when the same toolset is used. Debug symbols and local build receipts are
outside that comparison.

1. Prepare the source and libraries described in `development/docs/plugin-api.md`
   and `development/plugins/world-observer/docs/se104.md`. Use matching headers
   and static libraries from each SDK. A game-compatible SDK checkout can point
   to the separate 1.44.0 API cache via `devbenchApi`.
2. For Physics, start with the seven include directories in `plugin-api.md`.
   Append the patched Bullet include root, the CLAW `stock-fsmp` directory and
   its `upstream` subdirectory, in that order. Add `LinearMath.lib` to
   `libraries` and `BT_USE_SSE_IN_API` to `defines`. The CBPC and FSMP inputs
   must be the real matching DLLs from the relevant packages. They are read to
   verify identities and construct separate manifests. They are never copied.
3. For the VR reader, save each archive named in
   `plugins/world-observer/dependencies.json` as `<key>-<tag>.tar.gz` without
   unpacking or recompressing it. For the SE reader, save the raw files listed
   under `providerAPIs` in `se-dependencies.json` with the listed filenames.
4. Check the wait helper inputs against `docs/se-wait.md`. For the virtual
   driver, cache the upstream archive from `driver.archive` in
   `dependencies/driver-0ce091e.zip` under the external runtime. The driver
   builder separately fills `dependencies/driver-source-files` on its first
   online build. Use `--offline` on subsequent builds to require that cache.

```powershell
$src = (Resolve-Path ./development).Path
$deps = 'D:/TestBuilds/inputs'
$work = 'D:/TestBuilds/autotest'
$api = "$deps/devbench/include"
$native = "$src/tools/native"
$reader = "$src/plugins/world-observer/tools"

python -IB "$native/verify_sdk.py" --physics-toolchain "$deps/physics.json" --se-manifest "$deps/se.json" --wait-commonlib "$deps/wait/commonlib" --wait-prefix "$deps/wait/prefix"
python -IB "$reader/build_se.py" --build-dir "$work/reader-se" --sdk-manifest "$deps/se.json" --devbench-api-cache $api --provider-api-cache "$deps/providers"
python -IB "$reader/build.py" --build-dir "$work/reader-vr" --source-archive-cache "$deps/tarballs" --devbench-api-cache $api
python -IB "$native/build_se_wait.py" --commonlib "$deps/wait/commonlib" --prefix "$deps/wait/prefix" --output "$work/wait"
python -IB "$native/build_physics.py" --toolchain "$deps/physics.json" --devbench-api-cache $api --se-cbpc "$deps/se/cbp.dll" --vr-cbpc "$deps/vr/cbp.dll" --fsmp "$deps/hdtsmp64.dll" --output "$work/physics"
```

To build the VR adapter directly from the checkout, run
`python -B -m skyrim_autotest.build_driver --runtime D:/TestBuilds/autotest/runtime --offline`
from `development/common/src/main`. Omit `--offline` to fill the source cache.
From the repository root, run `python -IB development/common/src/test/tests/test_driver_lease.py --runtime D:/TestBuilds/autotest/runtime`
to exercise the protocol against those exact headers. Keep the original build
directory for this test. It compiles in a fresh temporary directory, isolates
`PROGRAMDATA` and checks the acknowledgements for accepted and rejected inputs.
Neither step starts MO2 or the game, registers a driver or replaces live files.

Stop on any failed command. `verify_sdk.py` compares the release SDK against
`sdk-lock.json`. It sorts exact relative POSIX header names, hashes each file,
then hashes the concatenated UTF-8 names, each followed by one NUL byte and
the 32 raw digest bytes. The wait helper's selected CommonLib source files use the same recipe. Libraries are checked separately. A developer can use
`plugin-sdk/plugin.py` for a separate custom build. A release with different
inputs needs new evidence, updated pins and affected in-game checks.

After verifying each native receipt, put only the respective
`Release/SkyrimWorldObserver.dll` under `$work/world/se` and `$work/world/vr`.
Compare the emitted schema hashes with `world_state.BUILDS`. Build the source
kit, verify its manifest, then assemble the four archives with the same inputs.

```powershell
python -IB "$src/tools/build_distribution.py" --output "$work/dist"
$sha = (Get-FileHash -Algorithm SHA256 "$work/dist/manifest.json").Hash.ToLowerInvariant()
python -IB "$src/tools/build/build_nexus.py" --distribution "$work/dist" --manifest-sha256 $sha --world-dir "$work/world" --se-wait-dir "$work/wait" --observers "$work/physics/optional" --devbench-api-cache $api --vr-runtime "$work/runtime" --output "$work/packages"
```

The archive builder compares input identities to the checked-in runtime pins.
A successful offline build proves packaging consistency. Game qualification
requires installation from those exact archives with verified dependencies.
