# Native preview verification · 2027-01-02

This page records the offline stage. For subsequent tests on the shared host,
see [live SE and VR acceptance and rollback](native-live-acceptance.md).

Private builds only. Autotest `236521500065319dbeeb25897348a5a15690867f`
on dev/action-catalog, Queue `29227a041a24c9c16f8dadce38f50f0854f45d11`
on dev/native-queue and Bridge `7d09da59a76c33fba22dc03568c7ed130d28113a`
on release_3.0.0. Production installations and the live Queue are unchanged.

| Package | Files | SHA-256 |
| --- | ---: | --- |
| Skyrim-Autotest-SE-AE-0.10.0.zip | 16 | `f2088c8fc4fa5e80ddcf4b4cf9b8048aff217f20095965eeeccedff17c3112dc` |
| Skyrim-Autotest-VR-0.10.0.zip | 22 | `118b63973a5321486815f17e7acb5e5ed308dd81b3ef4ae070716b580fabeebe` |
| Skyrim-Launch-Queue-0.7.0.zip | 6 | `2fe5a8f5a2c6f633ef74b1149a1fb6ae5f8521b562fec4f1cef23a0bb3b904b2` |

## Observations

* 76 C++ checks against a non-Skyrim Game and 23 against a substitute
  DevBench host. Both tests passed in a separate build without Queue, SKSE
  or CommonLib. A failed output writer was invoked once and an already
  applied command could be reconciled by ID without another modification.
* Native observer contract tests passed 5/5 for SE and 1/1 for VR. The
  build and trace suite passed 9/9. The pinned VR CommonLib emitted MSVC
  warning C5082 in IVirtualMachine::VTraceStack. The new adapter never
  calls that function directly. No SDK changes were made.
* The Queue build passed 6/6 CTest groups, with 124 scheduler and 94
  provider, display and ticket checks. The hidden Win32 window handled
  six display updates with mixed MO2 and Vortex rows. Five repeated
  private concurrency runs each admitted one of 16 clients, reconciled
  eight duplicate submissions, cancelled 14 waiters and preserved FIFO
  after broker interruption. Two separate builds produced identical EXEs.
* A read-only SQLite source was copied into a new directory. Migration
  and rollback on the copy preserved 2299 closed entries. No production
  schema, installation or live ticket was changed.
* The native Bridge model host `d39e2555` ran two sequential stand-ins
  in each of se, vr-hardware and vr-virtual. Each contract passed two
  scripts, two agent reads, two checkpoints on one synthetic ESS/SKSE
  pair, client receipt and restoration. All 18 discarded POST replies
  were reconciled by GET. Ownership checks matched PID and decimal
  FILETIME. In each mode reservation, download, settling and changed
  download sequence prevented premature handoff. The eligible pair
  transferred once. A separate handoff followed by an actual model-server
  replacement required recovery and held the next client until quiescence.
* The harness used a private Queue broker compiled with the shared
  scheduler and a test descendant compiled with the action library,
  authority and DevBench response code. Original OpenVR bytes were read
  only for the virtual fixture. There were no games, MO2 windows, SteamVR,
  hardware tests or live grants. Bridge/Research 7z hashes were checked
  separately. The packaged game DLLs have not been loaded in Skyrim.
* Each ZIP re-opened with the same file set and hashes. The independent
  extraction check matched each binary to its build and embedded version,
  verified the optional VR driver, accepted four examples and rejected six
  malformed commands per edition. The extracted Queue executable reported
  the expected version and parsed the three-target example. Repackaging
  with the independent portable build produced the same five output files.

## Checks planned after the offline stage

1. Coordinate an idle window and a single Queue cutover with a tested
   rollback. Keep the previous files, backups and download state. Never
   allow two schedulers to grant access to the same live resources.
2. On clean SE Test and VR Test profiles use the exact archives above.
   Verify mod priority, dependencies, VFS providers, active plugins and
   load order, Bridge capabilities, actual DevBench 1.46.0 registration,
   the loaded plugin version and game identity. Confirm that manual
   sessions, Vortex and active downloads are protected.
3. Exercise the actual scene, pose, node, menu and measured inventory
   changes in script and agent modes. Use the model and Bridge for
   launch and restart. Verify both loads in the game, both ESS/SKSE
   files per pair, lost replies, caller interruption, archived results,
   recovery, original settings, saves and cleanup. Check runtime variants,
   Root Builder and RootDNA separately, including supported Watchdog
   combinations. A synthetic run cannot qualify any of these.
4. Keep release approval separate. New archive bytes require renewed
   testing of affected cases.

## Reproducing the offline checks

Commands below use the current source layout. The recorded results above
belong to the commits named in the report.

Use clean source trees for Autotest and Queue until they are combined in a
release candidate. Both must have identical Git objects for the launch
channel. The worktrees can differ in CMake checkout line endings. Each
compilation is still tied to the SHA-256 of its own inputs. Use a separate
directory per build and separate scratch space. Keep outputs and logs
outside the source trees, installed software, profiles and Overwrite.

### Build

The following are development dependencies only. Use x64 Visual Studio and
CMake, Windows SDK with WinSQLite, Python 3.11+ with pefile for packaging,
PowerShell 7 and the [pinned native inputs](native-dependencies.md).
Use the multi-header nlohmann_json 3.11.3 include directory.
Replace angle-bracket arguments with absolute local paths.

```text
cmake -S development/products/autotest/core -B <core> -A x64 -DAUTOTEST_JSON_INCLUDE=<json-include> -DAUTOTEST_PROCESS_TESTS=ON
cmake --build <core> --config Release --parallel 1
ctest --test-dir <core> -C Release --output-on-failure
python -I -B <queue-root>/development/tools/build/build_queue.py --build-dir <queue-build> --json-include <json-include>
python -I -B development/tools/skyrim/build_se.py --build-dir <se-build> --devbench-api-cache <api> --sdk-manifest <sdk> --provider-api-cache <provider-api>
python -I -B development/tools/skyrim/build.py --build-dir <vr-build> --devbench-api-cache <api> --source-archive-cache <pinned-sources>
```

Build the core again with `AUTOTEST_PROCESS_TESTS=OFF` to verify the
portable library and C callback against a substitute host without the
Windows Queue channel or either game SDK.

### Isolated contract test

Use the corresponding Bridge test tools and the private model host built
from the same revision. Do not point a test at a running service or the
production database. The scratch directory must already exist. The Qt
location supplies dependencies on PATH and is never launched.

```text
python -I -B development/products/autotest/core/src/test/bridge_process.py --bridge-tests <bridge-root>/development/src/test/native --fixture <model-host> --probe <core>/Release/bridge-probe.exe --broker <queue-build>/Release/fixture_broker.exe --qt <directory-with-Qt-and-dlls> --scratch <scratch> --stock-openvr <verified-original-file>
```

The optional last argument enables the vr-virtual contract by copying a
pinned OpenVR file into the private fixture. There is no VR runtime in this
test. Use normal Python mode with assertions enabled. The test calls native
components from a developer harness representing the model. All three
processes are separate from the game installations. The server launches
a test descendant with a substitute Game implementation, the same core,
transport callback and Queue authority. Only private test channels work.

### Package and check

```text
python -B development/tools/build/package_native.py --se-build <se-build> --vr-build <vr-build> --queue-source <queue-root> --queue-build <queue-build> --core-build <core> --devbench-api-cache <api> --vr-runtime <approved-driver-build> --output <new-output>
pwsh -NoProfile -File development/tools/build/verify_native.ps1 -Packages <new-output> -SeBuild <se-build> -VrBuild <vr-build> -QueueBuild <queue-build> -Scratch <scratch>
```

The second command expands the trusted local previews into a new scratch
directory and verifies entries, binary and product versions, the driver,
schema parity, examples, negative requests and the extracted Queue version
and example configuration. It never loads a game DLL. Repackage to another
empty destination and compare SHA256SUMS.txt before handing off the builds.
