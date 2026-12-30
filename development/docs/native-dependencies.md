# Native dependencies and rebuilds

The SE/AE and VR downloads contain ready-to-use Windows x64 binaries. Running
them requires no compiler. Install the Skyrim edition of [DevBench 1.44.0 or
newer](https://www.nexusmods.com/skyrimspecialedition/mods/181326) as its own
MO2 mod. Launch Queue runs under the external Python interpreter. Speech Broker
is optional and supplies its own audio runtime and models.

The paths below refer to the `development` directory in the
[Skyrim Autotest repository](https://github.com/Vhodnoylogin/skyrim-autotest).
Use the revision matching the archive. Keep all dependency checkouts, compilers'
working directories and build products outside the source tree and MO2.

## What each archive contains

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

The adapter builds a credited fork of the [SkyrimVR Devkit source](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/tree/dedb8ab33fc46b25ecee191f882951c064422505)
with [ar-zadeh's emulator](https://github.com/ar-zadeh/VR-Emulator-Driver)
as its upstream lineage. It uses the [Valve OpenVR driver header](https://github.com/ValveSoftware/openvr/blob/v1.26.7/headers/openvr_driver.h).
`build_driver.py` verifies individual source files, adds the Autotest protocol,
builds the DLL, and checks its receipt. The upstream binary is never substituted
for the adapter. See `docs/driver-protocol.md` for ownership, button masks,
expiry and acknowledgement. A driver acknowledgement and a pose read in the
game are separate observations.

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
