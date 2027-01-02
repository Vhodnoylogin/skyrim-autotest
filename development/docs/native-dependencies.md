# Native builds

The Windows x64 game packages and scheduler run without an installed Python
interpreter. Development uses Visual Studio C++ and the Windows SDK, CMake,
the multi-header nlohmann JSON 3.11.3 include directory, Python 3.11+,
`pefile` for package inspection, and PowerShell 7.3+. Work from the repository
root. Use fresh external directories for all caches, builds and outputs.
Use the matching branch for both sides of the shared IPC channel.

## Build inputs

- For SE, prepare the [SDK manifest](skyrim/se104.md), matching static libraries
  and headers. Cache the raw provider API files listed in the
  [SE lock](../products/autotest/adapters/skyrim/se-dependencies.json).
- For VR, cache each exact source tarball from the
  [VR lock](../products/autotest/adapters/skyrim/dependencies.json)
  as `<key>-<tag>.tar.gz`. Do not unpack or recompress them.
- The [DevBench API cache](#devbench-host-and-c-api) and the runtime host
  have distinct versions. Reference game tests use DevBench 1.46.0.
- For the virtual driver, place the original [Devkit archive](https://github.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/blob/0ce091e25dc908c62867c9f27f12d623a9485f4b/null%20driver.zip)
  under `<runtime>/dependencies/driver-0ce091e.zip`. Prepare
  `<runtime>/dependencies/driver-source-files` with the
  [catalogued files](../products/autotest/adapters/vr/driver_sources.json)
  and pinned OpenVR header. The first build can acquire missing source files
  if you omit `--offline`. The tool never installs a driver.

## Offline build and verification

Replace placeholders with absolute paths. The commands assume matching
Autotest and Queue sources in the same checkout. Keep the working tree
clean while building. The scratch directory must already exist.

```text
cmake -S development/products/autotest/core -B <core> -A x64 -DAUTOTEST_JSON_INCLUDE=<json-include> -DAUTOTEST_PROCESS_TESTS=ON
cmake --build <core> --config Release --parallel 1
ctest --test-dir <core> -C Release --output-on-failure
python -I -B development/tools/build/build_queue.py --build-dir <queue> --json-include <json-include>
python -I -B development/tools/skyrim/build_se.py --build-dir <se> --devbench-api-cache <api> --sdk-manifest <sdk> --provider-api-cache <provider-api>
python -I -B development/tools/skyrim/build.py --build-dir <vr> --devbench-api-cache <api> --source-archive-cache <tarballs>
python -I -B -m unittest discover -s development/products/autotest/adapters/skyrim/tests
python -I -B -m unittest discover -s development/tools/physics-evidence/src/test
```

From the `development` directory run the driver recipe and its private test.

```text
python -B -m tools.vr.build_driver --runtime <runtime> --offline
python -I -B products/autotest/adapters/vr/test/test_driver_lease.py --runtime <runtime>
```

From the repository root package and independently extract the results.

```text
python -B development/tools/build/package_native.py --se-build <se> --vr-build <vr> --queue-source <checkout> --queue-build <queue> --core-build <core> --devbench-api-cache <api> --vr-runtime <runtime> --output <out>
pwsh -NoProfile -File development/tools/build/verify_native.ps1 -Packages <out> -SeBuild <se> -VrBuild <vr> -QueueBuild <queue> -Scratch <scratch>
```

Use the immutable bytes of a tested release for installation. A rebuild can
change binary identity even with the same compiler. A successful archive
check verifies its own manifest and build inputs. It cannot extend a live
test result to changed bytes. See the [release evidence](native-rc-acceptance.md)
and the [previous SDK notes](history/native-dependencies.md) for historical
hashes and limitations.

## Save Inspector

Build the independent inspector separately. CMake uses Python for its offline
test suite. A packaged CLI needs only Windows x64. The reusable static library
has a separate [SDK guide](../products/plugins/save-inspector/SDK.md).
Choose an empty output directory outside the checkout.

```text
cmake -S development/products/plugins/save-inspector -B <inspector> -A x64 -DAUTOTEST_JSON_INCLUDE=<json-include>
cmake --build <inspector> --config Release
ctest --test-dir <inspector> -C Release --output-on-failure
python -I -B development/tools/build/package_inspector.py --build <inspector> --output <out>
```

## DevBench host and C++ API

The [DevBench build lock](../tools/build/dependencies.json) records the API
version, source commit and four exact SDK file hashes.
The [1.44.0 source](https://github.com/alandtse/devbench/tree/6d8be08e49bfa2c515b90d069594499952a6fa68/include)
is a separate build input. Copy `DevBenchAPI.h`, `DevBenchAPI.cpp`, `COPYING`
and `COPYING.LESSER` without line-ending conversion into one cache directory.
Both game targets check all four files. The archives include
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
* `products/autotest/adapters/devbench/DevBenchHost.h` includes the game headers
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
The [VR build recipe](../tools/vr/build_driver.py) adapts only the pinned
source tree. The [driver input checks](../tools/vr/vr_driver.py) verify both
headers, the recipe, the upstream catalogue, the binary and the two settings.
The [driver protocol](driver-protocol.md) describes the lease and acknowledgements.
