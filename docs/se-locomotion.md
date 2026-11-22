# Player locomotion observations in Skyrim SE

`AutotestSELocomotionObserver.dll` is a read-only DevBench inspect extension for
the exact flat runtime 1.7.104.0. It uses public interface 001 and registers
`autotest_se_locomotion` after SKSE data loading. Its `player-locomotion/1`
payload records the loaded player reference `0x14`, base `0x7`, native handle,
positions in engine units, cell and worldspace form IDs, engine swimming and
movement flags, UI pause and blocking menu state, and the main freeze-time bit.
All fields come from one bounded main-thread task. `0x00000000` represents the
absence of a worldspace. Sample time comes from the producer's monotonic clock.

## Build and prepare an order

Use the pinned DevBench and CommonLib acquisition recipe in
[the standalone observer example](owned-snapshot-example.md). In the disposable
DevBench source directory, use the same Xmake target and dependencies as the
example with target name `AutotestSELocomotionObserver` and translation unit
`native/observation/SELocomotionObserver.cpp`. The accompanying header is in the
same directory. Keep the DLL and the native build evidence outside Git. The host
DevBench source requires no patch for this observer.

```powershell
python tools/prepare_owned_snapshot_example.py --edition se --locomotion --dll '<build>/AutotestSELocomotionObserver.dll' --output '<build>/locomotion' --cell QASmoke
```

Merge the generated configuration fragment into a reviewed SE operator
configuration and keep the existing managed pins. `config-check --scenario`
validates the schema and the generated manifest. The provided dry-room order
checks whether eight samples arrive with the expected identity, edition, fields
and units. It makes no claim about the player's activity. Use a separate order
for positive movement and swimming checks in a suitable cell.

## Qualification and evidence

Qualify with the exact staged build and admitted DevBench under Polygon. Capture
dry walking, stationary floating and moving in water as separate windows. Each
window should retain the scenario hash, game identity, provider hash, cell,
handle, world generation, producer times and all raw observations. A change of
player handle, process, world or cell invalidates comparisons across that change.
Retain UI pause, menus, freeze and unavailable samples when reviewing any gaps.

For a positive case require swimming and moving flags at fresh samples, with
independent horizontal displacement between nearby positions in the same world.
Producer span and largest producer gap describe the observation schedule.
Continuous swimming duration needs stronger evidence than sparse snapshots.
Estimate coverage using actual sample times and a predeclared maximum gap. A
missed sample ends the bounded series and preserves the available prefix.

See the [extension ABI](test-extension-abi.md) for series arguments and files.
The self-test does not issue input. To qualify manual swimming, coordinate the
active window with the operator. Timed simulated input remains a separate
executor capability.
