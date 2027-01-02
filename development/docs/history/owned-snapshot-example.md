> Historical reference. For current commands see the [native guide](../native-actions.md).

# Build an independent DevBench observer

[OwnedSnapshotExample.cpp](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/native/examples/OwnedSnapshotExample.cpp) is a
small standalone SKSE plugin. It registers `autotest_example_player` at
SKSE `kDataLoaded` through DevBench's public interface 001. DevBench supplies
the inspect route. This plugin owns its read-only payload, including the
player FormID, loaded 3D status and world position in Skyrim engine units.
It schedules a bounded snapshot and returns the request nonce with data
copied on the independently admitted game thread.
It reports unavailable until its native world is active. On the exact
Skyrim VR 1.4.15.0 and SKSEVR 1.4.15.1 interface, Autotest may request a
bounded initial observation using the existing capabilities timeout. This
requires verified owned New Game readiness, and the native task rechecks the
loaded player, attached parent cell and unblocked interface. The read-only
initial epoch carries its cell and observation basis. It cannot authorize
timed writes or re-arm after a real load notification. Keep your own provider
kind distinct from existing registrations.

For the exact desktop SE 1.7.104.0 build, the example retains the original
SKSE load thread and independently checks that it still owns the unique
game window. The deferred SKSE probe confirms task delivery. The Player,
Locomotion and Look snapshots use a read-only path tied to the original window
thread. Build all three SE DLLs from the same revision. Their shared process
permit allows one active import transaction and stays held through restoration
and any callback still holding the request after timeout.

The [SE transport](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/native/observation/SEDirectPump.h) verifies the expected
Skyrim executable on disk, the mapped main image and its two known direct calls
to the imported `USER32!PeekMessageA`. It temporarily wraps that single import
in the current process for one bounded request. The wrapper forwards the
original call, message buffer, return value and last error. It allows a single
snapshot during an outermost, unfiltered `PM_REMOVE` call at one of the
verified sites when the original call reports no message. The callback checks
the thread and window ownership, the active native world and the request
deadline before reading. The path performs no nested dispatch, Papyrus call,
UI action or world mutation.

The provider refuses an unexpected executable, import, page state or window
owner. A window with no eligible call before the deadline yields no snapshot.
Cleanup clears the pending request and attempts to restore the original import
only while the wrapper still owns the slot. The executable on disk stays
untouched. Successful delivery and restoration require runtime evidence.

### VR snapshots with a busy window

On Skyrim VR 1.4.15 the window thread checks for messages at the start
of a frame. If a message is present it drains the queue at a second site
in the same loop. Waiting for the first check alone can starve a read on
every frame even when the game is responsive.

The VR reader validates both direct calls and both branches on the loaded
image. A read may run on an empty first check, or on an empty drain after
that same request observed the window owner receive a message at the
first check. A drain in isolation, a different thread, a nested peek or
a peek that still returns a message cannot deliver the snapshot.
The caller in `taskAuthority.callerRva` records which check delivered it.
The original timeout and the requirement to restore the import still apply.
Actions that change game state continue to require the first site.

The [native fixture](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/test/tests/native/owned_vr_pump.cpp)
checks forwarding, paired delivery, rejected calls, expiry, restoration
and one-shot effects using a separate Windows test window.

The [reused header](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/native/observation/OwnedSnapshotProvider.h) keeps the
bounded task, nonce and native lifecycle checks with the provider. The small
example supplies just the readout policy used by those checks.

## Acquire the SDK and build

Use Xmake 3.1.1 and x64 MSVC from the [DevBench acquisition recipe](devbench-modern-se.md#reacquire-and-build-externally).
The standalone consumer uses the official DevBench 1.44.0 SDK and its CommonLibVR
source. Use a matching Autotest source checkout or extracted portable ZIP for
the build inputs. A wheel installation can validate the generated scenario
and manifest once the consumer has been built.

Choose a new external directory and obtain the pinned SDK there. The relevant
submodule pins are CommonLibVR `abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7`,
and OpenVR `60eb187801956ad277f1cae6680e3a410ee0873b`. This target only
uses the Skyrim submodule. Check the recursive output and use the clean SDK tree
without any prebuilt CommonLib library.

```powershell
$autotest = 'C:/path/to/extracted-autotest'
$sdk = 'C:/TestBuilds/owned-snapshot/sdk'
$build = 'C:/TestBuilds/owned-snapshot/example'
git clone --no-checkout https://github.com/alandtse/devbench.git $sdk
git -C $sdk checkout --detach 6d8be08e49bfa2c515b90d069594499952a6fa68
git -C $sdk submodule update --init --recursive -- lib/commonlibsse-ng
git -C $sdk submodule status --recursive
if (Test-Path "$sdk/lib/commonlibsse-ng/lib/commonlibsse-ng.lib") { throw 'Use the pinned CommonLib source' }

foreach ($dir in @('native/examples', 'native/observation', 'tests/native')) {
    New-Item -ItemType Directory -Path "$build/$dir" | Out-Null
}
$files = @(
    'native/examples/OwnedSnapshotExample.cpp'
    'native/examples/OwnedTimedActionExample.cpp'
    'native/examples/OwnedTimedActionState.h'
    'native/observation/VRSaveMappingObserver.cpp'
    'tests/native/vr_save_mapping_observer.cpp'
    'tests/native/owned_vr_pump.cpp'
    'tests/native/owned_timed_action_example.cpp'
    'native/observation/EngineRuntime.h'
    'native/observation/DevBenchHost.h'
    'native/observation/OwnedSnapshotProvider.h'
    'native/observation/SKSETaskThread.h'
    'native/observation/SEGameWindow.h'
    'native/observation/SEDirectPump.h'
    'native/observation/SEDirectPumpImage.h'
    'native/observation/SEPumpPermit.h'
    'native/observation/SEExistingHandle.h'
    'native/observation/SELocomotionObserver.cpp'
    'native/observation/SELookObserver.cpp'
    'native/observation/SELookGeometry.h'
    'native/observation/SECameraBasis.h'
    'native/observation/SEObserver.h'
    'native/observation/SECameraObserver.cpp'
    'native/observation/VRInitialWorld.h'
    'tests/native/owned_snapshot_example.cpp'
    'tests/native/se_camera_observer.cpp'
)
foreach ($file in $files) {
    Copy-Item -LiteralPath "$autotest/$file" -Destination "$build/$file"
}
Copy-Item -LiteralPath "$autotest/tools/native/owned_snapshot_example.xmake.lua" -Destination "$build/xmake.lua"
Copy-Item -LiteralPath "$autotest/tools/native/owned_snapshot_example.lock" -Destination "$build/xmake-requires.lock"

$env:AUTOTEST_DEV_BENCH_SDK = $sdk
Remove-Item Env:SkyrimPluginTargets, Env:COMMONLIB_PREBUILT, Env:COMMONLIB_PREBUILT_DIR, Env:GITHUB_ACTIONS -ErrorAction SilentlyContinue
Set-Location -LiteralPath $build
xmake f -c -y -m releasedbg -a x64 --skyrim_se=y --skyrim_ae=y --skyrim_vr=y --skse_patch_safety=y --rex_ini=y --skse_xbyak=y --rex_json=n --rex_toml=n --tests=n
if ($LASTEXITCODE -ne 0) { throw 'Xmake configuration failed' }
if ((Get-FileHash ./xmake-requires.lock).Hash -ne (Get-FileHash "$autotest/tools/native/owned_snapshot_example.lock").Hash) {
    throw 'Unexpected dependency lock change'
}
function Build-ObserverTarget([string]$Name) {
    xmake build -y -j 6 $Name
    if ($LASTEXITCODE -ne 0) { throw "Build failed for $Name" }
}
Build-ObserverTarget AutotestExampleObserver
Build-ObserverTarget owned-snapshot-check
& './build/windows/x64/releasedbg/owned-snapshot-check.exe'
if ($LASTEXITCODE -ne 0) { throw 'Snapshot check failed' }

# For VR save/load
Build-ObserverTarget AutotestVRSaveMapping
Build-ObserverTarget vr-save-mapping-check
& './build/windows/x64/releasedbg/vr-save-mapping-check.exe'
if ($LASTEXITCODE -ne 0) { throw 'VR mapping check failed' }
```

For the optional SE movement, look and camera observers, continue in the same shell.

```powershell
Build-ObserverTarget AutotestSELocomotionObserver
Build-ObserverTarget AutotestSELookObserver
Build-ObserverTarget AutotestSECameraObserver
Build-ObserverTarget se-camera-check
& './build/windows/x64/releasedbg/se-camera-check.exe'
if ($LASTEXITCODE -ne 0) { throw 'SE camera check failed' }
```

Use a temporary shell for these environment settings. The [standalone Xmake
project](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/tools/native/owned_snapshot_example.xmake.lua) compiles the public
API companion and CommonLib independently of the DevBench host. Its [package
lock](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/tools/native/owned_snapshot_example.lock) pins the package versions
and the Xmake repository commit used by this consumer. Verify the copied lock
after configuration and retain the exact compiler, SDK, package and DLL hashes.
The DLL is `build/windows/x64/releasedbg/AutotestExampleObserver.dll` under
`$build`. The harness checks the parser, lifecycle and timeout with synthetic
transport inputs. A host-side message pump fixture can test forwarding and
admission rules. Qualify actual SE delivery, world observations and cleanup on
the pinned Skyrim, DevBench and SKSE builds in a live Polygon run.

## Generate and validate an example order

From the Autotest repository or portable distribution, generate the manifest,
configuration fragment and scenario in a new external directory:

```powershell
python "$autotest/tools/prepare_owned_snapshot_example.py" --edition se --dll "$build/build/windows/x64/releasedbg/AutotestExampleObserver.dll" --output 'C:/TestBuilds/owned-snapshot/example-se'
```

The generator takes the closed schema from the example source and pins the DLL
and manifest bytes. Merge the fragment into a separate reviewed platform
configuration, retaining existing entries in `staged_plugins` and
`test_extensions`. Use `--edition vr` to render VR inputs for a compatible
build and the VR platform configuration. Both examples request New Game
through the selected edition's common bootstrap. The example requires a
native lifecycle event before any snapshot becomes available. The common
executor establishes gameplay readiness in QASmoke, then takes two read-only
observations. Each checks the player FormID, loaded 3D, units and three numeric
coordinates.

Validate offline from that same distribution:

```powershell
python "$autotest/run.py" --config 'C:/TestBuilds/owned-snapshot/operator.json' config-check --scenario 'C:/TestBuilds/owned-snapshot/example-se/example.scenario.json'
```

Before using the read as in-game evidence, qualify the exact DLL and DevBench
host together in a Polygon window for the selected edition. Retain the
registration descriptor, both step results, run and world identities, and
restoration receipt. `config-check` checks the inputs. Runtime registration,
game-thread observations and restoration require a game run.

Use `--series` with the same observer DLL to generate a standalone four-sample
scenario instead. It requires the player FormID, loaded 3D, game-world units
and the main-thread phase in each reply. Generate it into a new directory.
After a qualified run, use `verify-snapshot-series --run-directory <archive>
--index 0` to replay its native observations. The standalone example API
reports the player FormID and does not expose a runtime handle.

## Build the timed actor example

The [timed example](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/native/examples/OwnedTimedActionExample.cpp) registers
the read-only `autotest_example_timing` provider and one Papyrus native function,
`AutotestTimedExample.StartPulse`. It applies alpha `0.5` to one locally
observed disposable NPC of base `Skyrim.esm:013475` in QASmoke, then attempts
to restore its original alpha after 120 ms. The timed example admits the exact
Skyrim SE 1.7.104 and Skyrim VR 1.4.15 / SKSEVR 2.0.12 paths used by the Player
example. A Win32 worker schedules each bounded edge. The retained window owner
runs each edge at the verified outer pump site, after restoring the original
import pointer and page protection. The actor must still match its original
runtime handle, cell and active native world. A VR startup observation can
admit capabilities; a genuine SKSE activation is required for a timed write.
The completed receipt gives the two actual producer times, including scheduling
delay. A timeout after a callback claims an edge forbids replay. A failed reset
can schedule one compensation for the same actor and the still-owned alpha.
The compensation keeps the operation refused.

Copy the following additional inputs from Autotest into the corresponding
paths in the pinned SDK build directory:

```text
native/examples/OwnedTimedActionExample.cpp
native/examples/OwnedTimedActionState.h
native/observation/EngineRuntime.h
native/examples/AutotestTimedExample.psc
tests/native/owned_timed_action_example.cpp
```

Build the DLL and execute the deterministic native scheduler tests:

```powershell
xmake build -y -j 6 AutotestTimedActionExample
xmake build -y -j 6 owned-timed-action-check
& './build/windows/x64/releasedbg/owned-timed-action-check.exe'
```

Compile `AutotestTimedExample.psc` to `AutotestTimedExample.pex` with a Skyrim
Papyrus compiler and matching game script declarations for `Actor` and its
base types. Set an external PEX output directory. A Skyrim SE Creation Kit
compiler can emit this native-only script in Skyrim's PEX format. Pin the
compiled bytes for each selected packet.

```powershell
$compiler = 'C:/path/to/Creation Kit/Papyrus Compiler/PapyrusCompiler.exe'
$declarations = "$build/native/examples"
$stockScripts = 'C:/path/to/Skyrim stock Papyrus sources'
$compiledScripts = 'C:/TestBuilds/owned-snapshot/scripts'
New-Item -ItemType Directory -Path $compiledScripts -Force | Out-Null
& $compiler 'AutotestTimedExample.psc' "-f=$stockScripts/TESV_Papyrus_Flags.flg" `
  "-i=$declarations;$stockScripts" "-o=$compiledScripts"
```

Generate the packet using the exact selected test instance's `overwrite`
directory:

```powershell
python "$autotest/tools/prepare_owned_snapshot_example.py" --timing --edition se `
  --dll "$build/build/windows/x64/releasedbg/AutotestTimedActionExample.dll" `
  --pex 'C:/TestBuilds/owned-snapshot/scripts/AutotestTimedExample.pex' `
  --overwrite 'D:/MO2 Test SE/overwrite' --output 'C:/TestBuilds/owned-snapshot/timing-se'
```

Use `--edition vr` with a separately reviewed VR configuration and overwrite
directory. Merge the fragment's `staged_plugins`, `vfs_pins`, and
`test_extensions` into the existing lists. Add the `native_session.nativeBindings`
entry and its fixture base, preserving any other declared native policies. The
generated PEX and DLL pins establish the expected loose winners. Use compatible
DevBench and World Observer builds for readiness, short-lived actor identity
and Papyrus checks.

Run `config-check --scenario <timing.scenario.json>` against the merged config.
The four-step example spawns the fixture, reads alpha `1.0`, submits one native
request, and reads the restored alpha with both producer events. It requests
neither a save nor a load. Use a disposable profile and keep saves outside
the pulse interval. The provider attempts cleanup on lifecycle changes and
only emits completion after an observed reset. The native harness exercises
the scheduler without Skyrim.

To qualify the pulse within one full SE or VR run, add `--full-cycle` to the
generation command and use `timing-full-cycle.scenario.json`. Merge the same
fragment into the edition's full-cycle operator configuration. Keep the
independent snapshot example, the edition's platform observers, and its
save/load settings. The full scenario creates a fresh, nonpersistent fixture
after save/load checks have finished in QASmoke. VR keeps its normal
RealmLorkhan start and physical pickup sequence. For the optional direct Vive
Activate variant, also pass `--direct-vive-primary` and stage its separately
pinned [control map](vr-pickup.md).

```powershell
python "$autotest/run.py" --config '<merged-full-cycle-operator.json>' config-check `
  --qualification --scenario '<packet>/timing-full-cycle.scenario.json' --profile '<test source profile>'
```

Generate into a new external directory for each edition and variant. Use the
operator's exact overwrite path for the PEX, and leave the timed DLL and PEX
in external storage for the executor's reversible staging. Follow the
[full-cycle evidence and dispatch requirements](executor-qualification.md#evidence-and-result).
Registration, actual game-thread alpha and teardown still need qualification
in each edition. See the [timed receipt contract](test-extension-abi.md#measure-a-timed-operation-at-its-source).
