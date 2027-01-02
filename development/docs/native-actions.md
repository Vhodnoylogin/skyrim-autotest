# Skyrim Autotest 0.11.0 for Windows x64

Run a sequence of in-game checks or let your model choose the next action
from live observations. Both modes share one catalogue of actions. The plugin is
a DevBench extension, so there is no standalone Autotest launcher.

This build uses Launch Queue 0.7.0. Use a matching build of the game
plugin for any later Queue protocol or broker change. Bridge 3.0.1 was
used in development on both editions.

For unattended VR restarts use the stock character editor. The optional
RaceMenu VR 2 0.1.125 combination on Skyrim VR 1.4.15 can fail at desktop
exit even at the initial main menu with the Autotest plugin disabled.
An exit error prevents a successful restart test. Never mark such a run
as passed based on a completed character edit.

## Install or upgrade

1. Use a dedicated MO2 test instance with isolated saves and settings.
   Back up existing profiles, settings and saves. Drain the existing queue.
   Install [MO2 API Bridge 3.0.x](https://www.nexusmods.com/skyrimspecialedition/mods/194799)
   in the manager and Launch Queue 0.7.0 once per account outside MO2.
   Follow the Queue archive's START-HERE.md to configure targets and start the broker.
2. Install the SKSE loader and scripts for your game and the corresponding
   Address Library. Register the loader in MO2 under the title `SKSE`.
   Install [DevBench 1.46.0](https://www.nexusmods.com/skyrimspecialedition/mods/181326)
   separately. Use the x64 Microsoft Visual C++ runtime. Check that DevBench
   is reachable locally and registered in the game you control.
3. Disable the previous Autotest core and any other copy of SkyrimWorldObserver.dll.
   Install the matching SE/AE or VR ZIP directly as a separate MO2 mod.
   The archive starts at the Data level. Verify the winning file is
   `SKSE/Plugins/SkyrimWorldObserver.dll`. Keep documentation and notices with it.
4. Use a controller that can call the local Queue CLI, Bridge HTTP API and
   DevBench tools. Give it this guide, the Queue guide, the Bridge API and
   the requested test. The in-game plugin has no access to your Bridge key.
   Keep all service endpoints local and keep credentials out of prompts.
   The 0.9.0 Python launcher, MCP commands and 0.6.0 Queue are incompatible.
   Restore all previous components together if you roll back.

Reference setups are Skyrim SE/AE 1.7.104.0 with SKSE64 2.3.1 and Skyrim VR
1.4.15 with SKSEVR 2.0.12. Check the reported runtime, catalogue and required
actions on every other build. SE/AE provider-specific SKEE and OBody observations
are restricted to their qualified ABI. A reference to a node requires loaded 3D.

### Preparing the game root

Choose one method. The in-game plugin does not manage deployment.

* With no root manager, install the matching SKSE files beside the game
  executable before preparation. Install its Data files as a mod. For VR
  include the original bindings directory. Verify the loader and file hashes.
* With Root Builder, use the supported Bridge deployment configuration.
* With RootDNA, remove Root Builder from the test instance's plugins directory
  before using RootDNA. Follow the package manifest for the plugin folder
  name (`root_dna`). For SKSEVR use three file links and a directory junction
  for `bindings`. Individual hard links to the JSON files conflict with
  source configuration protection.
* With File Watchdog (`file_watchdog`), start with a clean, isolated Overwrite.
  Do not request temporary staged plugins. Use a protected configuration
  mod for DevBench and verify its VFS provider. After each exit wait for
  verified sorting or a confirmed absence of output before continuing.

For unattended tests enable DevBench's `alwaysActive` only in the dedicated
setup. Use protected settings or a registered Bridge resource with known
original bytes. Never overwrite shared user settings to obtain a pass.

## Scope

The game plugin runs C++ actions through a game adapter. The model uses
Bridge before launch, after exit, on restart and during recovery. Neither
Autotest nor Queue requires Python. Third-party MO2 plugins may have their
own dependencies.

The VR archive includes the open virtual headset and controller adapter.
It is inactive by default. Virtual VR requires stock OpenVR and an external
controller implementing the supplied driver protocol, exclusive input
ownership and verified restoration. Do not replace a live headset session.
The separate physical headset path needs its own qualification. Video,
benchmarks, physics control and speech are outside these packages.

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

Use the menu actions below to start and load. To create a save use the
DevBench `game` tool. A successful save request
requires both a newly listed save in game and a complete pair at Bridge.
After loading, verify an independent marker such as an inventory count. Bridge handles the process and
environment, not the act of saving inside the game.

### Bridge and Queue checklist

Keep the same queue ticket and environment lease across a restart. Use
a new operation ID for every distinct change. Retain all intent records
outside MO2 before sending requests.

| Phase | Interface | Evidence required |
| --- | --- | --- |
| Discovery | GET `/session?include=ping`, GET `/environment?sourceProfile={encoded-source-profile}&devbench=1` | Instance, boot, selected profile, source order and provider |
| Prepare | POST `/environment/prepare` | Temporary profile, lease, ready state, VFS pins and original protection |
| Start | POST `/run` with SKSE, then GET `/operations` | Matching operation and run, exited loader, one related live game with exact creation time |
| Bind | Queue `bind`, DevBench `autotest` catalogue | Fresh session and generation, matching game edition and version |
| Observe | GET `/environment?saves={leaseId}&launchOperationId={launchOperationId}` | Complete, stable, independently verified pairs only |
| Checkpoint | POST `/environment/checkpoint` at `awaitingCheckpoint` | All pairs, current launch ID, prepared state before restarting |
| Return | POST `/environment/restore` with save receipt when required | Accepted receipt, restored profile and original data, then Queue release |

Replace placeholders in braces with actual values. URL-encode the source
profile name as UTF-8. Supply all identity fields from the current Bridge API. Capability checks
include `environmentScope=profile-vfs-deployment/1`, `launchBinding=lease-process/1`,
`operationLookup=route-operation/1`, `launchStatus=bound-launch/1`,
`environmentReservation=manager-reservation/1` and observer access. The
save workflow additionally needs `environmentOwnedSaves=client-save-pairs/2`.
An unavailable optional capability rules out only the affected workflow.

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
| `ui.snapshot` | `{}` | Registered names, all layers, pause, modal state and completeness |
| `ui.list` | `name`, optional `path` | Observed rows, selection, context and permitted interactions |
| `ui.choose` | Same target, `observation`, `index`, optional `activate` | Select a verified row and optionally request activation |
| `dialogue.leave` | `name` set to `dialogue`, `observation` | Ask to exit the same NPC conversation |
| `ui.dismissTutorial` | `observation` | Dismiss the top tutorial with its `ui.snapshot` layer's `dismissObservation`. Verify closure and read the exposed screen again. |
| `ui.journal`, `ui.mcm` | `expected`, `open` | Request the journal or its SkyUI configuration panel to open or close |
| `ui.notifications` | `{}` | Visible HUD messages, queued count and sampled history |
| `ui.inspect` | `name`, optional `path` | One Scaleform node, members and truncation flag, starting at `_root` |
| `ui.dialog` | `{}` | Active message, ordered buttons and a short-lived observation ID |
| `ui.answer` | `observation`, `index` | Dispatch of one zero-based choice on that exact message |
| `ui.framework` | `{}` | Optional SKSE Menu Framework main window and input state |
| `ui.frameworkOpen` | `expected`, `open` | Set its main window from the observed Boolean to the desired Boolean |
| `menu.inspect` | `{}` | State, entries, selected row and New Game or Quit selection |
| `menu.selectNew`, `menu.confirmNew` | `{}` each | Select New Game then separately confirm the selected action |
| `menu.saves` | `{}` | Up to 256 visible ESS files, newest first, with byte sizes and native file timestamps as decimal strings |
| `menu.openLoad` | `{}` | Open the enabled Load item on the main menu |
| `menu.showAllSaves` | `{}` | Select Show All Saves only if the character filter is visible |
| `menu.selectLoad` | `name` | Choose an exact stem from the populated SaveLoad list. Observe SaveLoadConfirm |
| `menu.load` | `name` | Confirm the same visible save or request a named save from a playable world. Check that the world actually changes |
| `menu.selectContinue`, `menu.continue` | `name` | From Main select the newest save, observe MainConfirm with continueSelected, then confirm the same stem |
| `menu.return` | `{}` | Request return from a playable world |
| `menu.selectQuit`, `menu.confirmQuit` | `{}` each | Select and confirm desktop exit |
| `intro.inspect` | `{}` | Detected startup provider, MQ101 stage, selector and player controls |
| `intro.skip`, `intro.restore` | `{}` each | Select the stock quick start on New Game confirmation, then restore the owned selector |
| `character.inspect` | `{}` | Player race, sex, name, weight, face data, editor and naming state |
| `character.controls` | `{}` | Editor races, presets and sliders, indices, ranges, steps and supported callbacks |
| `character.race` | `observation`, `index` | Select an observed race by its row |
| `character.slider` | `observation`, `index`, `value` | Set a supported slider within its measured range and step |
| `character.finish`, `character.showName` | `{}` each | Request completion, then expose a missing name field after confirmation |
| `character.name` | `name` | Submit a verified name through the editor |

Check `ui.snapshot.layers` even if a menu has no unique registered name.
Such layers have a null name, an explanation and their stack index. When
`complete` is false, avoid decisions based on the absence of a named menu.
`ui.inspect` reads only paths under `_root`. No script or callback is
accepted as an argument.

Read `ui.list` with `name` set to `dialogue`, `inventory`, `mcm.mods`,
`mcm.pages` or `mcm.options`. For a different list use the exact menu name
and its Scaleform `path`. A fresh observation is valid for at most 30 seconds
and one selection. Check the speaker, requested row and available actions
before passing the same target, observation and zero-based index to
`ui.choose`. Selection alone is the default. Activation requires a supported
dialogue or MCM target. Read the new topics, page or option state afterwards.
`dialogue.leave` likewise needs a fresh list. Check that the conversation
closed. No choice may be inferred from a translated label alone.

For MCM, open the journal first and then the configuration panel. Verify
each transition separately using `ui.list` on `mcm.mods`. Its
`context.panelState` must reach `open` or `closed` before the next action.
A page may still be loading after the panel opens. Wait for the requested
page and fresh entries with `canSelect` before choosing a row. During a fade
or page refresh, wait and read again. SkyUI VR can leave the container
visible at zero panel opacity. Close the panel before closing the journal.
Check `enabled`. Empty cells, headings, hidden or disabled options and
unknown option types or flags cannot be selected. A successful selection
does not change a setting unless activation was explicitly requested.

Poll `ui.notifications` while the HUD is visible. The latest 64 observed
occurrences are kept per world generation. An unchanged visible message is
counted once. Short messages between polls can be missed. `evicted` signals
that earlier records have left the history.

Read `character.controls` again after every choice. A change can rebuild
the entire list. Use the zero-based index in that response. A preset is
an editor's built-in head preset, not a file import. Use `character.inspect`
and a new list to verify the actual sex, race, appearance and weight.
Never supply a raw callback name.

Each change requires an explicit permit. A dispatched request can complete
later. Re-read the catalogue after a load, check the new generation and
verify scene, inventory marker, quest and controls as appropriate. Wait for
`MainConfirm` with the correct selection before confirming. For a vanilla
skip use `intro.skip` in place of `menu.confirmNew`. Never apply that
selector to an alternate start. A quick start changes the initial quest
state. Use a disposable test character.

To load an older save after a fresh start, use `menu.openLoad` from `Main`.
Read `menu.saves.browser.state`. In `CharacterSelection` choose
`menu.showAllSaves` once. Wait for `SaveLoad`, `browser.ready` and a
`menuIndex` for the desired file. The file list is sorted by modification
time. The displayed list can have another order. The adapter
matches the number from the fixed Skyrim ESS header with `fileNum` in
the movie. A number shared by multiple files or rows has no `menuIndex`.
Unrecognised headers also prevent this match. Do not guess a row from
a shortened button label. Pass the exact `name`
without the extension to `menu.selectLoad`, wait for `SaveLoadConfirm`
and confirm the same name with `menu.load` within 30 seconds. In a
playable world, `menu.load` takes the name directly. To resume the newest
save from `Main`, use `menu.selectContinue`, observe `MainConfirm` and
`continueSelected`, then call `menu.continue` with the same name.
An unexpected prompt, a changed file or missing proof requires inspection.
Never repeat a dispatch based on a timeout alone.

Use `ui.dialog` again if the box, generation or buttons change. Only the
latest observation can authorize a choice for up to 30 seconds. Check the
full text and labels. An exact record match identifies a candidate. The
initiator can remain unknown even when the callback module or winning
plugin is known. The optional `movieAsset` is the file name reported by
Scaleform. Use Bridge evidence to identify its provider separately.
`relatedAction` links an editor confirmation to an outstanding completion
request in the same editor. It does not identify the originating script.
For character creation require `finishPrompt`, answer the
identified confirmation, check `nameReady`, submit the name and compare
the actual player data after the editor closes. Re-observe after changing
the framework window. Its public interface exposes no general widget tree.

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
deadline, default 5000 ms. Mutation dispatch is limited to 500 ms.
IDs use 1–128 ASCII letters, digits, dots, underscores or hyphens. The
process accepts up to 16384 distinct admitted command IDs.
