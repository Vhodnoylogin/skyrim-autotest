> Historical reference. For current commands see the [native guide](../native-actions.md).

# Player locomotion observations in Skyrim SE

`AutotestSELocomotionObserver.dll` is a read-only DevBench inspect extension for
the exact flat runtime 1.7.104.0. It uses public interface 001 and registers
`autotest_se_locomotion` after SKSE data loading. Its `player-locomotion/1`
payload records the loaded player reference `0x14`, base `0x7`, native handle,
positions in engine units, cell and worldspace form IDs, engine swimming and
movement flags, UI pause and blocking menu state, and the main freeze-time bit.
All fields come from one bounded read on the verified SE window thread. The
sample requires an existing player handle. `0x00000000` represents the
absence of a worldspace. Sample time comes from the producer's monotonic clock.

## Build and prepare an order

Use the pinned DevBench and CommonLib acquisition recipe in
[the standalone observer example](owned-snapshot-example.md). Build the
`AutotestSELocomotionObserver`, `AutotestSELookObserver` and
`AutotestExampleObserver` Xmake targets from the same revision to retain the
shared import permit. Keep the DLLs and the native build evidence outside Git.
The host DevBench source requires no patch for this observer.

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
active window with the operator.

## One witnessed native movement hold

For the SE 1.7.104.0 candidate, use the combined DevBench 1.36 candidate with
`input.fencedHold` from [the composition recipe](devbench-136-se-combined.md)
and the locomotion observer described above. Record their exact DLL hashes in
the SE operator configuration as `se_motion.devbenchSha256` and
`se_motion.locomotionSha256`. Install the same pinned DLLs in the disposable
profile, using the normal staged plugin configuration if applicable. An
ordinary scenario step can request a movement hold once the executor has
confirmed gameplay readiness and admitted both providers.

```json
{
  "name": "Observe forward movement and verify stop",
  "tool": "platform",
  "timeout": 30,
  "args": {
    "operation": "input.perform",
    "request": {
      "domain": "se-gameplay",
      "action": "move-hold",
      "actionId": "dry-corridor-forward",
      "direction": "forward",
      "durationSeconds": 4,
      "locomotion": "not-swimming",
      "minimumTravelGameUnits": 20,
      "minimumSampledMovementSeconds": 2.5
    }
  }
}
```

Use [the QASmoke candidate](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/se-movement-hold.scenario.json)
with a verified clear start or adapt the step to the intended fixture. Start
stationary in one cell with movement controls enabled. Hold duration is 2–50 seconds.
Reserve at least 18 additional seconds in the step timeout for discovery,
validation, release and settling. Directions are `forward`, `back`, `left`
and `right` and are resolved to the actual in-game keyboard mapping. Use
`swimming` only for a fixture where the player is already stationary in water
and the engine reports swimming. Every action ID is single-use within the run.
The original short `move` action remains available.

The release evidence is a native input-poll acknowledgement for the exact
owner, key and generation, followed by a neutral keyboard and two adjacent
stationary snapshots within the maximum sample gap. A completed movement also requires a streak of at least three fresh,
moving, same-player and same-cell snapshots. Each snapshot is bracketed by
live lease observations. The streak must reach the requested net horizontal
displacement over at least two observed moving intervals. Evidence includes the
streak's producer span and largest gap, the accepted samples, and both input
edges. The step reports movement observed during the hold. It cannot establish
world-axis heading, gait, the duration of uninterrupted movement, or the state
of an unsampled frame.

`sampledMovement` describes the whole hold rather than only the qualifying
streak. It keeps the host acknowledgement-to-release-request span, sample
count, maximum native gap, and counts of moving, stationary, stalled and
cadence-gap intervals. `sampledMovementNs` sums bounded adjacent intervals
whose endpoints both indicated movement and whose horizontal positions
advanced. The host delays before and after the observation window remain
separate from the producer clock. `continuousMovementProven` is false.

Use the optional `minimumSampledMovementSeconds` when a test needs a floor
on that sampled evidence. Leave time for the unsampled start and release
margins when choosing the floor. A shortfall keeps the sampled observations
and release receipt and fails that action. A mod-specific classifier can
apply a stricter activity rule or evaluate separate holds without crediting
the gaps between them.

If an acknowledgement or the sample stream becomes uncertain, the executor
tries one scoped release against the same owned world. It records available
evidence and prevents replay of the same action. The native lease watchdog
limits any unresolved key hold. A clean release and a motion failure can both
be present in a single result. Inspect `seMotionAttempts` in `result.json`
and the underlying input and observer receipts in `steps.jsonl`. Each accepted
sample embeds both original keyboard status responses, including the exact
owner, key, generation and remaining lease on each side. The remaining lease
cannot grow within or between samples or exceed the original bound. A rejected bracket
keeps its available partial evidence in `incompleteSample`. Keep the entire
run journal to match each native observer nonce and each scoped request to
the original tool replies.
