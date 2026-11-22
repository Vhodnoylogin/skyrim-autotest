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

Use the x64 MSVC and Xmake toolchain from the
[DevBench acquisition recipe](devbench-modern-se.md). Obtain the official
DevBench 1.36 checkout at `cb0c0a9898f656e6df9697570026e7ef2705c44f` and
initialize its recursive submodules in a disposable build directory. The
CommonLibVR submodule must be `abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7`.
Use `include/DevBenchAPI.h` and `include/DevBenchAPI.cpp` from that exact
checkout. Keep the SDK checkout, build output, binaries and hashes outside
Autotest Git. The intended DevBench and SKSE builds must also support the
actual game runtime selected for later qualification.

In the disposable DevBench checkout, append this non-default target to its
`xmake.lua`, using the absolute path to the example source. The example
declares the SKSE exports in its translation unit.

```lua
target("AutotestExampleObserver")
    set_default(false)
    set_kind("shared")
    add_deps("commonlibsse-ng")
    add_packages("nlohmann_json")
    add_includedirs("include")
    add_files("<Autotest>/native/examples/OwnedSnapshotExample.cpp", "include/DevBenchAPI.cpp")
target_end()
```

Use the dependency lock and the isolated configuration command from the
[pinned 1.36 recipe](devbench-136-arraydecode.md#explicit-offline-build-and-controls).
Compile the single example target with `xmake build -y -j 6 AutotestExampleObserver`.
Record the compiler, SDK, source and DLL hashes. The DevBench host requires no
change to its runtime registration or tool implementation for this example.

For offline regression checks, add a second non-default target with
`set_kind("binary")`. Give it the same dependencies, plus the example source
directory as an include path. Compile
[`tests/native/owned_snapshot_example.cpp`](../tests/native/owned_snapshot_example.cpp)
and `include/DevBenchAPI.cpp` in that target. The test includes the example
translation unit directly and probes the lifecycle, parser and timeout using
a synthetic task queue. The actual observation of player state still requires
a game session.

## Generate and validate an example order

From the Autotest repository or portable distribution, generate the manifest,
configuration fragment and scenario in a new external directory:

```powershell
python tools/prepare_owned_snapshot_example.py --edition se --dll '<build>/AutotestExampleObserver.dll' --output '<build>/example-se'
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
python -m skyrim_autotest --config '<build>/operator.json' config-check --scenario '<build>/example-se/example.scenario.json'
```

Before using the read as in-game evidence, qualify the exact DLL and DevBench
host together in a Polygon window for the selected edition. Retain the
registration descriptor, both step results, run and world identities, and
restoration receipt. `config-check` checks the inputs. Runtime registration,
game-thread observations and restoration require a game run.
