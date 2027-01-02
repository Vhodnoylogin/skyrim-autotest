# Skyrim Autotest 0.10.0 · private native preview

Use only on a disposable test setup with the matching native Queue 0.7.0
and MO2 API Bridge 3.0.0 capabilities. This is an offline-tested development
build. In-game acceptance of these DLLs remains open. Keep the previous
installation intact until a coordinated test window.

## Components and scope

Choose the matching SE/AE or VR archive. Install the archive at the Data
level as a separate mod. Keep one provider for
`SKSE/Plugins/SkyrimWorldObserver.dll`. Use the matching game, SKSE,
Address Library where required, x64 Microsoft Visual C++ runtime and
DevBench. The expected test host is DevBench 1.46.0. Its shared API sources
match the pinned 1.44 kit. Confirm actual registration and runtime health.

The two action modes run inside the game plugin. The model uses the Bridge
API directly before launch, after exit, on restart and during recovery.
There is no separate Autotest executable, bundled interpreter or Python
requirement for these actions. Queue is a separate per-user installation.

The VR archive also carries the optional open virtual driver and its notices.
No driver is registered or enabled automatically. Controller setup and use
of this native path with a headset or emulator still require separate tests.
No voice worker, benchmark, physics control, video recording or mod manager
is included. Existing observer measurements remain available separately.

## Session lifecycle

1. Create an exclusive Queue ticket and acquire it. Keep heartbeats running.
   Never interrupt a manual session. For MO2 use Bridge to observe the
   instance, boot, selected profile and capabilities. Select a donor and a
   new temporary profile ID, then request preparation. Record exact IDs,
   VFS, profile, isolated saves and configuration evidence outside the mod.
2. Ask Bridge to launch SKSE with the current lease, run ID and a unique
   operation ID. On a lost response read the matching operation by route
   and client operation ID with expected instance and boot. An unknown
   result never authorizes another launch. A changed manager boot requires
   recovery. Bind the Queue ticket to the confirmed live game.
3. Find the DevBench tool `autotest` on the current game endpoint. MCP
   arguments and the body of `POST /api/tool/autotest` have the same shape.
   Read the catalogue below for each process and after a load. Verify
   `game.edition` and `game.runtime` against the requested game. A catalogue
   entry advertises implementation support. The world or an object might
   still be unavailable at execution time.
4. Use the same run ID as Bridge. For a command that modifies the game,
   supply the entire unchanged command to Queue `permit` first. Every step
   verifies its own process and launch. Keep detailed results, decisions
   and operation IDs in a separate run directory. Never put credentials in
   those reports. Re-read after a change of world generation.
5. Observe the process exit through Bridge. Wait through deployment return
   under the same lease. For owned saves, wait for a complete observation
   and checkpoint the whole verified ESS and SKSE set, including byte sizes
   and SHA-256. A partial observation means wait for a fresh GET within the
   deadline. The model may then request a new launch within the same lease.
   Bind it separately and discover its new session. Never reuse a permit.
6. Before final restore, copy each confirmed pair to the caller's separate
   run directory and verify the exact bytes. Supply the client save receipt
   for nonempty pairs. Require Bridge to confirm the original profile and
   environment, then return the ticket. On incomplete proof keep the ticket
   in recovery and preserve all originals. Do not bypass Bridge by editing
   the profile or deployment files.

Menu navigation, new game, save and load are not among the six native
actions below. Use the separately qualified in-game interface for those
steps and verify actual game state. Bridge handles the process and
environment, not the act of saving inside the game.

## Discover

```json
{"protocol":"autotest-actions/1","operation":"catalog"}
```

The reply includes `session`, `generation`, `game`, `actions` and `limits`.
Inspect each action's `available`, `reason`, `modifies`, `requires`, `args`,
`result`, `space` and units. Substitute the actual run, session, generation,
object IDs and a fresh command ID in the examples below. Names and FormIDs
belong to the Skyrim adapter.

| Action | Arguments | Successful observation |
| --- | --- | --- |
| `inspect.scene` | `{}` | Readiness, loading, main menu, pause, character creation and modal flags |
| `object.pose` | `ref` | Reference XYZ in engine units, angles in radians, scale, cell and world |
| `model.node` | `ref`, `name`, optional `firstPerson` | Loaded node translations, scales and row-major rotations in local and world space |
| `ui.menu` | `name` | Exact menu name, open and paused flags |
| `inventory.count` | `item` | Player item count |
| `inventory.add` | `item`, `quantity` | Measured before, added and final counts for 1–100 items |

Use `player` or a nonzero runtime reference such as `0x00000014` for
`ref`. For `item` use a nonzero runtime inventory base FormID. Confirm the
ID in the actual load order. Spatial results include a monotonic sampling
time. A missing frame is represented by null. A node's transform alone
cannot establish deformed mesh vertices or final rendered appearance.

## Execute

A script checks all step shapes and known capabilities before it starts.
It stops on the first failure. Earlier completed actions remain in effect.
Only a nonempty object may be used for `expect`. Objects match recursively
by the named fields, arrays match in order and numeric types must agree.

```json
{
  "protocol":"autotest-actions/1","operation":"script",
  "run":"20270102-120000-abc123","session":"100-111","generation":1,
  "id":"inspect-01","timeoutMs":5000,
  "steps":[
    {"action":"inspect.scene","args":{},"expect":{"ready":true}},
    {"action":"object.pose","args":{"ref":"player"}},
    {"action":"inventory.count","args":{"item":"0x0000000F"}}
  ]
}
```

An agent sends one step at a time with the same syntax. The following
example modifies an owned test save and requires a matching write permit.

```json
{
  "protocol":"autotest-actions/1","operation":"agent",
  "run":"20270102-120000-abc123","session":"100-111","generation":1,
  "id":"add-02","steps":[
    {"action":"inventory.add","args":{"item":"0x0000000F","quantity":1}}
  ]
}
```

## Retrieve measurements and reconcile timeouts

```json
{
  "protocol":"autotest-actions/1","operation":"receipt","detail":"raw",
  "run":"20270102-120000-abc123","session":"100-111","id":"inspect-01"
}
```

Default output is compact. Raw output adds the original measurement where
available. The receipt covers the same sample with no new game action.
The last 16 results are retained in the process. Older IDs stay reserved.
An ID conflict, expired receipt, uncertain write, lost process or missing
confirmation must never trigger an automatic retry. Inspect the actual
result first. After `generationChanged` or `staleGeneration`, read the
catalogue and check the new scene before deciding on another command.

The input schema ships as `actions.schema.json`. Limits apply to UTF-8
bytes as well as argument shapes. Up to 64 steps share one 10–30000 ms
deadline, default 5000 ms. Inventory mutation dispatch is limited to 500 ms.
IDs use 1–128 ASCII letters, digits, dots, underscores or hyphens. The
process accepts up to 16384 distinct admitted command IDs.
