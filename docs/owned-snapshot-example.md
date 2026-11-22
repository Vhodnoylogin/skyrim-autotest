# Build an independent DevBench observer

[OwnedSnapshotExample.cpp](../native/examples/OwnedSnapshotExample.cpp) is a
small standalone SKSE plugin. It registers `autotest_example_player` at
SKSE `kDataLoaded` through DevBench's public interface 001. DevBench supplies
the inspect route. This plugin owns its read-only payload, including the
player FormID, loaded 3D status and world position in Skyrim engine units.
It takes the snapshot through a bounded `SKSE::GetTaskInterface()->AddTask`
call, then returns the request nonce with the data copied on the game thread.
It reports unavailable before New Game, during a save load and after a failed
load. Keep your own provider kind distinct from existing registrations.
The [reused header](../native/observation/OwnedSnapshotProvider.h) keeps the
bounded task, nonce and native lifecycle checks with the provider. The small
example supplies just the readout policy used by those checks.

## Acquire the SDK and build

Use Xmake 3.1.1 and x64 MSVC from the [DevBench acquisition recipe](devbench-modern-se.md#reacquire-and-build-externally).
The standalone consumer uses the official DevBench 1.36 SDK and its CommonLibVR
source. Use a matching Autotest source checkout or extracted portable ZIP for
the build inputs. A wheel installation can validate the generated scenario
and manifest once the consumer has been built.

Choose a new external directory and obtain the pinned SDK there. The relevant
submodule pins are CommonLibVR `abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7`,
OpenVR `60eb187801956ad277f1cae6680e3a410ee0873b` and cpp-mcp
`f1117d5286efe6477ddd14322703f034615b6c0e`. Check the recursive submodule output
and use the clean SDK tree, with no prebuilt CommonLib library.

```powershell
$autotest = 'C:/path/to/extracted-autotest'
$sdk = 'C:/TestBuilds/owned-snapshot/sdk'
$build = 'C:/TestBuilds/owned-snapshot/example'
git clone --no-checkout https://github.com/alandtse/devbench.git $sdk
git -C $sdk checkout --detach cb0c0a9898f656e6df9697570026e7ef2705c44f
git -C $sdk submodule update --init --recursive
git -C $sdk submodule status --recursive
if (Test-Path "$sdk/lib/commonlibsse-ng/lib/commonlibsse-ng.lib") { throw 'Use the pinned CommonLib source' }

foreach ($dir in @('native/examples', 'native/observation', 'tests/native')) {
    New-Item -ItemType Directory -Path "$build/$dir" | Out-Null
}
foreach ($file in @('native/examples/OwnedSnapshotExample.cpp', 'native/observation/OwnedSnapshotProvider.h', 'tests/native/owned_snapshot_example.cpp')) {
    Copy-Item -LiteralPath "$autotest/$file" -Destination "$build/$file"
}
Copy-Item -LiteralPath "$autotest/tools/native/owned_snapshot_example.xmake.lua" -Destination "$build/xmake.lua"
Copy-Item -LiteralPath "$autotest/tools/native/owned_snapshot_example.lock" -Destination "$build/xmake-requires.lock"

$env:AUTOTEST_DEV_BENCH_SDK = $sdk
Remove-Item Env:SkyrimPluginTargets, Env:COMMONLIB_PREBUILT, Env:COMMONLIB_PREBUILT_DIR, Env:GITHUB_ACTIONS -ErrorAction SilentlyContinue
Set-Location -LiteralPath $build
xmake f -c -y -m releasedbg -a x64 --skyrim_se=y --skyrim_ae=y --skyrim_vr=y --skse_patch_safety=y --rex_ini=y --skse_xbyak=y --rex_json=n --rex_toml=n --tests=n
xmake build -y -j 6 AutotestExampleObserver
xmake build -y -j 6 owned-snapshot-check
& './build/windows/x64/releasedbg/owned-snapshot-check.exe'
```

Use a temporary shell for these environment settings. The [standalone Xmake
project](../tools/native/owned_snapshot_example.xmake.lua) compiles the public
API companion and CommonLib independently of the DevBench host. Its [package
lock](../tools/native/owned_snapshot_example.lock) pins the package versions
and the Xmake repository commit used by this consumer. Verify the copied lock
after configuration and retain the exact compiler, SDK, package and DLL hashes.
The DLL is `build/windows/x64/releasedbg/AutotestExampleObserver.dll` under
`$build`. The harness checks the parser, lifecycle and timeout with a synthetic
task queue. Actual player observations require a game session with compatible
DevBench and SKSE builds.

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
