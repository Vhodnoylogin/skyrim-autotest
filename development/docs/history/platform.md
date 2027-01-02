> Historical reference. For current commands see the [native guide](../native-actions.md).

# Semantic platform backend

## World state through Autotest

Use the matching SE/AE or VR core. The agent can request a snapshot through
`world.read` in a scripted scenario or as an allowed live action. The MCP guide
exposes a ready-made step in `platform.worldSnapshot`.

```json
{
  "tool": "platform",
  "name": "Check the player model",
  "args": {
    "operation": "world.read",
    "request": {"observation": "world.snapshot", "refs": ["0x14"]}
  },
  "assert": [{"path": "refs.0.loaded3D", "equals": true}]
}
```

For a named node, add `"nodes":[{"ref":"0x14","name":"NPC Root [Root]"}]`
inside `request`. Request up to 16 nonzero reference IDs and 64 named nodes.
The optional `timeoutMs` is 100–3000 ms and must fit the step deadline. A
sample describes a single main-thread observation in world coordinates.
It cannot establish that a mesh was rendered or that a collision took place.
Autotest checks module identity, the current load generation, the reference
handles and sample order. An unavailable row fails the read.

The optional [VR Inventory selection observer](vr-inventory-selection.md)
provides a native FormID read for the currently selected Skyrim VR row and
supports one guarded virtual trackpad touch with an observed row change.

## Virtual Vive button input

In an owned VR file-driver session, `controller.perform` can issue one
`press-vive-button` action. Supply `hand` (`left` or `right`), `button`
(`application-menu`, `grip` or `trigger`), `holdSeconds` from 0.25 to 2,
and `expectedMenu`. Set `expectedMenu` to `null` for ordinary gameplay or
name the exact currently open menu, for example `TweenMenu`.

For an optional game-side input trace, add `"recordEngineInput": true`
to the button request. Use only in an isolated session with an idle DevBench
recorder. The recorder can include unrelated input and scene activity during
this step. Keep the trace private. The response includes
`engineInputRecording` with the relative evidence path, correlation ID,
input event count and limit flag. Check the raw events and the resulting
game state separately. An event count alone cannot establish which handler
consumed a button. A failed step may still have a trace in the run directory.

The action starts from the current neutral frame and keeps the head and hand
poses. Success requires driver acknowledgement, matching control observations
in the game process and a verified neutral release. Use a separate
`menu.read` or `world.read` step to check the actual result. Skyrim's loaded
bindings determine the result. On stock Vive, the primary Application Menu
shares the Tween and Ready Weapon actions. Use the hand and context configured
for your test. Physical hardware sessions use their own input route.

### Exercise the stock Vive Inventory menu

From an owned virtual Vive session, open Tween with a short
`press-vive-button` Application Menu input, then observe that Tween is open.
Use the following operations to highlight Inventory and confirm that selection.

```json
{"operation":"controller.perform","request":{"action":"touch-vive-tween-inventory","hand":"right","holdSeconds":0.25}}
{"operation":"controller.perform","request":{"action":"accept-vive-tween-inventory","hand":"right","holdSeconds":0.25}}
```

For a center-to-edge gesture, use `swipe-vive-tween-inventory` or
`swipe-vive-tween-magic` instead of the corresponding touch. The executor
checks the center contact, then sends the direction without a click.
The center has its own 0.5-second lease. The edge uses `holdSeconds`.
Both contacts require matching OpenVR samples. Inspect `targetOpened` after
release. If true, the native menu list and event sequence confirmed direct
opening. Do not send Accept. Check `messageBoxOpen` and `tweenOpen` before
continuing. A dialog is described without answering. If false, only the
highlight was observed and its frame must still match after release. These experimental actions are also available with
`recordEngineInput` for an isolated test. A driver observation alone
does not qualify a menu selection.

The touch sends the east trackpad touch without clicking. It requires a
different initial highlight and returns only after neutral release and
an observed Inventory highlight. The confirm reads that highlight again
immediately before its one trigger pulse. Poll `menu.read` for
`InventoryMenu` after confirmation to check whether it opened. Both actions
require positive VFS pins for the stock VR `Interface/TweenMenu.swf` and a
supported Vive `Interface/Controls/PC/controlmapvr.txt`. Extract the movie
from your own Skyrim VR archive and project those exact bytes into the
test profile to obtain a loose-file pin. See the
[player-input Inventory scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-vive-inventory-menu.scenario.json).

The [direct swipe example](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-vive-inventory-swipe.scenario.json)
opens the child menu without another trigger. Preserve the active profile's
Inventory movie, particularly when using SkyUI VR. A stock Inventory movie
over an active SkyUI installation can cause error 5. A retained Tween parent
is accepted for the child grip only when the same session observed the swipe
and the event stream confirms uninterrupted child ownership. Other dialogs,
menu reopens and world changes still block input.

Use the observed menu stack for follow-up input. The closing step in the
example requires Inventory as the sole blocker. The game may retain Tween
in the stack, in which case the operator can inspect the original menu
readback. The exact touch response and stack behavior require live checks.

### Open the stock Vive Magic menu

Open Tween with the same observed Application Menu input. The Magic route uses
one west trackpad touch and a separate trigger pulse.

```json
{"operation":"controller.perform","request":{"action":"touch-vive-tween-magic","hand":"right","holdSeconds":0.25}}
{"operation":"controller.perform","request":{"action":"accept-vive-tween-magic","hand":"right","holdSeconds":0.25}}
```

The actions use the same stock Tween movie and Vive control map pins. Check
`tweenMagic.afterFrame: 3` after the touch and `tweenMagic.beforeFrame: 3`
on confirmation. Then poll `menu.read` for `MagicMenu`. That read checks
the menu result separately from the observed and released input. Selecting
or activating a power needs its own input and game readback. Verify this
route in Skyrim VR for the installed bindings before selecting it in Polygon.

### Ready or sheathe an equipped VR weapon

In unpaused owned VR gameplay, use this opt-in action with the actual
primary physical controller, a positive `controlmapvr.txt` VFS pin and
the optional VR observer (version 1.2 or later):

```json
{"operation":"controller.perform","request":{"action":"ready-vive-weapon","hand":"right","slot":"right","formId":"0x0001397E","targetState":"drawn","holdSeconds":2.5}}
```

Use `targetState:"sheathed"` to check sheathing. The initial native state
must be settled and opposite. Supply the hold explicitly for the
installed profile. The example duration is a diagnostic input. It does
not define a threshold for Skyrim or a replacement UI.
`weaponTransition` contains the native before and stable after equipment
reads. A blocker such as Tween, even if it opened and closed during the
pulse, fails the step. The executor polls only state after release and
never repeats the button press.

### Time a virtual hand movement

In an owned Skyrim VR session using the virtual OpenVR file driver and
[DevBench 1.44.0 or later](configuration.md#devbench-inputs), use the
tracked-set 1.1 facility to move one hand from its current pose.

```json
{"operation":"controller.perform","request":{"action":"move-vive-hand","hand":"right","offsetMetres":[0.3,0,0],"durationMs":400}}
```

`offsetMetres` is an OpenVR tracking-space displacement up to 0.45 metres
in length. `durationMs` is the outward travel time, 150–1200 ms. The hand
briefly holds the endpoint and returns to its starting pose. The HMD,
other hand, and button state stay neutral. Allow at least 20 seconds for
the scenario step to check admission, playback, and release.

`controllerMotion` reports DevBench's completion, the total sequence
duration, and the original OpenVR input before and after playback.
In-game hand position, contact and damage are separate observations.
Use the world read tools or a mod-specific extension to check them.
This action is available to CLI scenarios and to local supervised model
sessions on the virtual route.

Add `"observeWorld":true` to sample game geometry. The VR core supplies
the read-only schema and verifies the native modules before the action.
The executor holds the endpoint for 1500 ms and collects one native
main-thread snapshot inside that interval, plus snapshots before and
after playback. It uses the same loaded player, cell and native
observation session throughout.

`controllerMotion.worldObservation.endpointDisplacementGameUnits`
and `returnDisplacementGameUnits` give distances from the baseline
separately for `left`, `right` and `head`. Pick tolerances in the
scenario for the moving hand, the other hand, and the headset. A late
or stale sample fails the step. An endpoint reading measures position
at the hold. Speed, contact and opponent health require their own
observations.

### Exercise a virtual Vive weapon swing

Prepare a nonpersistent NPC in the same scenario through a
[`fixture-npc` extension](test-extension-observations.md#world-observer-geometry).
Use its tag, the physical primary controller, and the exact drawn
weapon in the logical `right` slot. In left-handed play, use
`hand:"left"` with `slot:"right"`:

```json
{"operation":"controller.perform","request":{"action":"swing-vive-weapon","hand":"right","slot":"right","formId":"0x0001397E","actorTag":"MeleeTarget","offsetMetres":[-0.3,0,-0.1],"durationMs":400}}
```

The swing needs the virtual OpenVR route, the Ready Weapon observer
and control-map pins. Autotest checks the world reader and samples the
target together with the player during the held hand endpoint. It
checks stable health before dispatch and reads the same target after
one motion, with the equipped weapon still drawn. Each fixture allows
one swing, including a swing whose delivery response was lost.

`meleeObservation.healthChangePoints` is health before minus health
after. A zero value is valid readback. A scenario expecting damage can
assert a positive minimum alongside actual hand displacement. An
attacker or hit-event assertion needs a corresponding game observation.
Choose offsets for the actual weapon and scene. The example is a
diagnostic input.

Candidate `controller.perform` action `exchange_grip` accepts `fromHand`,
`toHand` (different physical left/right hands), an existing `referenceTag` and
`settleSeconds` in0.1..2. It requires the exact native reference in the source
hand, an empty receiver, matching live incarnation and already prepared source
grip-only/neutral receiver inputs. It issues source grip open and receiver grip
closed in one full-device command, with all poses unchanged. It performs no
approach, hand seeding, native GrabObject call, callback injection or task delay.
Prepare the receiver using ordinary bounded physical movement before this action.
The same absolute step deadline, world guards and recovery apply; an uncertain
publication never retries. Subsequent native held-reference/count checks are
required to establish actual transfer. Driver component updates and game input
consumption are not atomic merely because one command was issued.

This can attempt a genuine queued-release/regrab race without inserting host
roundtrips between the two grip changes. Qualify it separately in the actual
game before use. A race is exercised only when real native causal events show
enqueue < regrab < task for the same reference/serial/world. A normal transfer,
driver ACK, host timestamp or endpoint read cannot prove that interval. An unhit
interval stays not_exercised; do not alter subject guards or delay its tasks.

Generic actor fixture, scene/node and bounded contact-capture candidates are
documented in [actor scenes](actor-scenes.md). Their new mapping fields require
separate live qualification; they do not change already frozen platforms.

`world.read reference.state` separates loaded presence from stack quantity.
Exact `inspect refs` and Observer's main-thread exact-reference result are read
once, bracketed by the current world lifecycle. Loaded references still require
the actual integer stack count, base identity and a boolean `Is3DLoaded` result.
Deleted or unloaded Observer references, or its exact native `Reference not resolved`
lookup outcome, may return `existsInLoadedWorld:false`. An arbitrary empty response,
timeout, wrong reference, malformed boolean or other unavailable reason cannot.
For these absent states `id` identifies the requested historical tag; it does not
attest a live incarnation. `quantity` and `item` explicitly say `available:false`,
with no fabricated zero/count/base. Tombstone counts remain only in raw evidence.
Known tagged session/generation/handles are checked when available; a not-resolved
lookup has no current handle. This proves sampled absence from the loaded world,
not global permanent deletion, atomic quantity/presence, or continuous absence.
Raw provider responses are retained. Actions and physics reads keep their stricter
live-reference guards. This repair requires its own live qualification before
platform activation; historical results and mod orders remain unchanged.
The first successful live read retains its actual incarnation on the tag. An
id-only tag also checks an already acquired alias for that same FormID; conflicting
aliases or later handle reuse fail rather than silently binding a new object.

`controller.perform/release_hand` takes `hand` and `settleSeconds`: it opens only
that hand at the current controller pose, preserving HMD and the other hand.
It runs the common input gate but never recalibrates or approaches a target.
Use it after separately observed placement/held checks when the intended action
is release in place. Native empty-hand/storage assertions must follow; input
publication is not proof of release. Existing pose actions still mean approach.

Cleanup freezes final collection before file restoration. Recovery after a partial
restore preserves that manifest and its errors rather than recollecting removed
outputs. A changed frozen manifest remains a blocker; legacy missing checkpoint
is explicitly reported and never invents complete collection.

Live SKSE/SteamVR/bridge log collection pins the initial byte range from one open
file and verifies the same prefix twice. Appended tail bytes are recorded as outside
that snapshot; this is not an atomic or complete-history claim. Prefix rewrite,
truncation, replacement and read failures remain errors. Restart projection retains
the source snapshot metadata. Declared outputs/settings still require stable full
bytes; a live-log policy never relaxes their consistency checks.

Body-slot approaches correct the current observed FP hand target error using a
native wand tracking/world calibration, independently of hand IK or held-item
physics. Three bounded0.025m probes preserve all controller inputs, the HMD and
the other controller. Each native probe and return must be consumed before the
next publication; exact Observer session/generation/player identity, unchanged
rig devices and sampled HIGGS ownership are checked. Missing input, a changed
held reference or a nonrigid/extreme metric stops without replay. Raw nonlinear
FP hand feedback cannot supply world scale or arm lengths. The same snapshot's
TP shoulder/elbow/hand defines the workspace; the actual FP hand supplies servo
feedback. There is no fallback to a floating FP arm. These candidate changes
require native qualification. They do not assume a rigid absolute controller-to-skeleton mapping:
the avatar's response can change with pose and grip. Each update remains at most .01m; five seconds
without at least .005m reduction of target distance stops with a logged feedback
stall. Sideways motion alone cannot renew progress. A physical obstruction is
reported rather than overridden; subject fixtures may declare an explicit
clearance offset within their actual interaction zone and verify native behavior.

Candidate `controller.perform` action `grip_and_withdraw_from_body_slot` uses the
same explicit hand/slot/offset/targetBasis/avoidMouth fields as
`pose_hand_at_body_slot`, with `grip:closed`, `withdrawal:{units:metres,xyz:[...]}`
and `motionSeconds`. It approaches with an open grip, measures the actual loaded
centre and calibration, then closes and withdraws only that hand in increments
at most .01m. HMD and the other hand remain unchanged. Displacement is .1.. .6m,
motionSeconds .25..1.5s and requested speed at most2m/s; excessive actual
publication time aborts without replay/extension. `durationSeconds` is settling
after the stroke, not its motion budget. The sampled pre-edge arm/head geometry
guards reach and a straight path's mouth clearance; it does not prove continuous
collision clearance. Endpoint native geometry and later driver status are logged.
Actual held identity/inventory/callback assertions remain mandatory. This candidate
requires separate live qualification; existing centre-only evidence does not
qualify withdrawal, native callback delivery or item acquisition.

`platform` is an executor-local tool, not a new game HTTP endpoint. A Polygon
platform manifest can map polygon-actions/1 to `platform_mapping.operations()`.
The mapping is a candidate only; the operator must qualify exact source/binary,
configuration, request semantics and observed fields before dispatching mod work.
The originating mod order remains independent of provider selection.

The common executor must finish gameplay bootstrap before semantic requests.

Use `world.read` with `{"observation":"player.equipment"}` in SE or VR
to sample the loaded player's equipped hands, ammunition and weapon state from
DevBench. `playerEquipment.left`, `.right` and `.ammo` contain an exact
`formId` and `formType` or are explicitly `null` when empty. Match
`playerEquipment.worldGeneration` when comparing samples within the same run.
`weaponState` exposes all six native states. `settledDrawn` is true only for
`drawn` and `settledSheathed` only for `sheathed`. Transitional states have
both flags false. This read can sample while Inventory is open. An unavailable
slot, inconsistent native state or world change refuses the sample.

Every operation keeps its enclosing step's absolute deadline. Nested DevBench
calls retain owned-process/health checks and raw evidence; mutations are never
retried. Only semantic read operations can poll. Unsupported actions, fields,
identities and units fail closed rather than becoming successful observations.

The actor/base/morph candidate additionally supports `quantity` selectors
`actor-base-identity`, `actor-base-weight`, `body-morph-storage`, and actions
`set-race`, `set-sex`, `set-weight`, `set-body-morph`, `update-body-model`.
Actor requests require exact hexadecimal reference and base identities. Native
Papyrus actor/base sex, race, weight and keyed NiOverride storage are observed;
Observer session/generation/runtime handle bracket reads. Player reads include
these actor fields alongside health. A different base or incarnation fails.
Mutations run once and only readback may poll within the original deadline.
Sex changes use one fenced `player.sexchange` only when actual sex differs;
non-player sex mutation is unavailable. Weight uses explicit 0..100 units and
morphs use dimensionless coefficients. Update completion means the native
NiOverride function completed and loaded actor data returned; it does not
certify renderer synchronization, TRI deformation or final physics. This
extension requires its own actual game qualification before activation.

The speech candidate maps ordinary native SpeechBroker availability, interface,
adapters, ASR source, registered namespaces, localized vocabulary and existing
utterance data. Recognition counts use actual nonempty text and native vocabulary
score strictly above the requested threshold; awards additionally require native
IsWinner. Reads never inject utterances, register participants or bid. Returned
utterance records retain the subject probe's fields and millisecond latency;
they use bounded read batches, not an atomic auction snapshot. Batches contain
only explicitly allowlisted getters, at most16 calls and four workers, bracketed
by the same owned game identity and one absolute deadline. Missing/failed items
fail the read; there is no setter, fallback or automatic request replay. A changed
utterance text between record reads invalidates that record. Optional configured
subscriber namespaces avoid routing generic reads through Demo Subscriber.

One ordinary SelfTest request is recorded durably before dispatch. The current
SpeechBroker.log must contain exactly one newly appended localized start token;
only its matching native pong message establishes roundtrip completion. Log
rotation/replacement, process change, overlapping starts or missing templates
are unavailable. Pending evidence is not completion. Request timeouts never
replay. This adapter requires live qualification with genuine audio/model output;
offline checks or native request completion do not attest speech recognition.

Enabling owned saves is a capability setting, not a requirement that every test
load a fixture. Prelaunch mapping challenges remain mandatory for pinned-save
scenarios and any declared owned save/load/restart action, including postSteps.
A new game with none of these skips only the unused challenge. Runtime native
save-directory and nonce verification remain mandatory whenever a save action
actually requests the MO2 alias; late undeclared use cannot waive those guards.

New Game's initial cell is selected by the game and installed alternate start.
The executor verifies fresh main-menu/loading/cell events against the actual
native loaded player/cell, then completes known character creation and quiet
initial-world readiness. Only afterward may it request the declared fixture
cell once and verify fresh final gameplay readiness. Initial world, fixture
transition and subject-test start remain separate technical facts. A save-load
lifecycle during New Game is still rejected; unknown character UI is not guessed.

Implemented provider translations are scene/menu readiness, player health,
installed form lookup, exact reference/native loose stack quantity, inventory,
VRIK slot state, HIGGS held reference, existing Observer physics snapshots,
bounded physical controller poses/grip/release and explicit fixture-only
spawn/inventory/health/hand seeding. There is no subject-name switch. The current
candidate fixture adapter supports up to16 independently tagged single-item
references per world and the explicitly accepted placement specification. Tags
are never overwritten, and reused reference IDs are rejected conservatively.
The legacy probeObject stores the shared lifecycle cursor anchor; consuming
that first item does not invalidate other tags. No reference-incarnation proof
is implied. The new multi-tag behavior requires separate live qualification. Dynamic-reference reads are protected by the existing
contiguous lifecycle cursor; a world change invalidates tags. This is not an
atomic engine generation transaction.

`menu.read` accepts a case-sensitive menu name, for example
`{"menu":"InventoryMenu"}`. It reads the current native list and reports
`menu.open` and `menu.flagsAvailable`, retaining the original provider reply.
Stock DevBench reports which menus are open. A provider with `includeFlags`
must return matching native menu identities; `menu.pausesGame` and
`menu.freezeFramePause` are returned only for an open menu with both measured
flags available. Use `menu.flagsAvailable` to check availability. Omit the
selector for the existing unfiltered menu response.

The two flags belong to the menu. For a DevBench provider exposing the
[native Inventory probe](devbench-136-inventory-menu.md), use
`{"menu":"InventoryMenu","inventorySelection":true}`. One bounded UI task
returns `menu.worldPaused` from `RE::UI::GameIsPaused()` and reports
`menu.selection.status` as `closed`, `unavailable`, or `selected`. A selected
entry has its actual `menu.selection.formId`. A consumption test still needs
ordinary input and an observed inventory change. Before running an SE scenario,
the executor checks the owned endpoint for the read-only Inventory tool and the
fields used by the declared native reads and actions in both steps and post-steps.
Native Inventory inputs also require the registered `tapUi` action. A missing
tool or incompatible schema stops admission before the scenario dispatches.
The DevBench version floor applies independently of these capabilities.

Add `itemFormId` to this read to get `menu.item.formId`, `menu.item.count`, and
`menu.item.formType` for that exact player inventory form. Alchemy items expose
`menu.item.food` and `menu.item.poison` as separate booleans. The requested item
can still be measured if selection moves to another form or becomes unavailable.

To qualify unattended opening and closing with the native UI probe, opt in on
each transition. Use a distinct action ID for each input in the owned run.

```json
{"domain":"se-gameplay","action":"inventory-open","nativeUi":true,"actionId":"open-apple"}
```

Use `inventory-close` with its own action ID for closing. The executor requires
an unblocked UI input stack, the opposite starting menu and pause state, fresh
native observations and a stable cell. It pulses the actual `Quick Inventory`
binding in Gameplay or `Cancel` binding in Menu Mode once. It verifies
`inventory.open`, `inventory.paused`, and `inventory.worldCellFormId` after the
pulse. Closing also requires independent gameplay readiness in the same cell.
Calls without the opt-in use the existing adapter. This transition leaves item
selection to a separately witnessed navigation action.

After the intended item is selected, `input.perform` can request one ordinary
native activation through the same candidate provider.

```json
{"domain":"se-gameplay","action":"inventory-consume-selected","actionId":"known-apple","itemFormId":"0x00064B2E"}
```

Pin the fixture and installed item identity as usual. The action verifies an
unblocked, paused Inventory menu and a positive count of the exact selected
non-poison alchemy form. It records the action ID and intent before one native
Accept key press and release. It checks a fresh paused sample of the same item
for an exact decrement of one, retaining the selection and count evidence and
input receipt separately. A refused, stale, or uncertain activation does not
retry. The last UI observation and queued input are separate game operations.

For a native `menu.read` on `InventoryMenu`, `inventorySelection` alone can be
used in either edition with a compatible provider. The `navigation` and
`inventoryEquipment` fields require SE even when the executor includes both
editions. VR rejects these fields before dispatch. This restriction concerns
the PC menu interface. VR controller equipment observations are separate.

The [SkyUI 6.11 SE candidate](devbench-136-inventory-menu.md) can select an
exact item using one observed keyboard movement at a time. Supply the
observed category flag, a distinct action ID and a limit of 1 to 32 inputs.
This example assumes the profile was qualified with Food flag 16.

```json
{"domain":"se-gameplay","action":"inventory-navigate-skyui","actionId":"select-apple","itemFormId":"0x00064B2E","categoryFlag":16,"maxInputs":8}
```

Use `inventory-consume-selected` with `"skyUi":true` and a second action ID to
activate the witnessed item using the physical Enter key. The action verifies
the exact selected FormID immediately before dispatch and then checks the
quantity change in the same open, paused Inventory. An unexpected selection,
layout change, missing receipt or wrong quantity leaves the outcome for review.
This route needs its exact movie and provider qualified on SE before use.

With the equipment-aware Inventory provider in SE, request one ordinary
equip or unequip from the already selected row through `input.perform`.

```json
{"domain":"se-gameplay","action":"inventory-equip-selected","actionId":"equip-dagger","itemFormId":"0x0001397E","skyUi":true}
```

Use `inventory-unequip-selected` with a different action ID for the reverse
transition. `skyUi:true` uses physical Enter with the verified SkyUI item-list
focus and row. For a stock Inventory scenario select the row separately and
omit `skyUi` to use the current Menu Mode Accept binding. Qualify each movie
and binding in its own test profile.

The action requires a single copy of a weapon or armor and the opposite actual
worn state. It verifies the same game, endpoint, world and menu cell. After one
key press and release it checks the exact unchanged count and the native worn
flag while the menu is paused. A weapon also needs matching engine hand evidence.
`equipment.observedHands` records observed sides without assigning a hand in
the request. For armor the evidence establishes worn state. Biped slots require
their own observation. An unknown action outcome remains recorded and blocks
replay.

To observe the same facts independently use `menu.read` with `inventorySelection:true`,
`inventoryEquipment:true` and `itemFormId` for `InventoryMenu`. The read-only data
is under `menu.item.equipment`. The capability gate verifies the owned
DevBench schema before the scenario begins. The example
[SE SkyUI equipment scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/se-inventory-equipment.scenario.json)
also closes Inventory and corroborates equipment in the resumed game world.

An SE attack can request `requireEngineHit:true` to collect a matching
[native hit witness](devbench-136-engine-hit.md). The result exposes the
observed engine event and the target's health delta separately.

For an ordinary engine wait, use `input.perform` with a unique action ID and
an explicit calendar tolerance in game hours.

```json
{"action":"wait_game_hours","actionId":"first-rest-day","hours":24,"toleranceGameHours":0.1}
```

Autotest verifies the owned DevBench `wait` descriptor before scenario
actions, including the integer hours range. At the action it requires an
owned, ready world with unblocked menus. It records the calendar and durable
intent, then sends one `wait {"hours":24}` request within the step's deadline.
The engine uses its native wait gate and temporarily suppresses its wait
autosave on this route. A typed completion reply is a transport receipt.
Autotest reads the calendar separately afterward in the same owned world
and cell.

Skyrim SE 1.7.104.0 also needs the [native SE wait scope](se-wait.md).
The SE mod includes it. The executor stages it only for a planned wait,
checks its VFS and loaded image identity, and requires native start and
stop on the game window thread. The temporary freeze of the ordinary
animation update ends before the final calendar sample. A missing or
conflicting scope blocks the operation. All handshakes use the existing
action deadline. Other runtimes keep their existing routes.

`wait.elapsedGameHours` is the change in fractional `daysPassed` multiplied
by 24. `wait.clockDisagreementGameHours` checks how that change agrees with
the wrapped `gameHour` reading. A sample needs both measurements, and
`wait.completed` requires them to agree within the declared tolerance.
Choose a tolerance smaller than the requested hours and half the day-clock
cycle. The 0.1 in the example is a test parameter. Qualify it with the
selected runtime and timescale. DevBench's scene tool does not report
whether Skyrim substituted its fallback hour when the underlying global is
unavailable. An unchanged elapsed-days reading cannot pass a wait.

To read the calendar independently use `world.read` with
`{"observation":"game.calendar"}`. Two waits use two distinct action IDs.
Duplicate IDs and steps outside the executable scenario section are rejected
before setup.
Retain `wait.before.daysPassed` and `wait.after.daysPassed` for each. This
proves measured calendar passage for the controlled wait. A mod test still
needs its own observables for activity, updates and the effect being tested.
An interrupted request or missing evidence never triggers another wait.
A game-seconds setter, actual sleep and real-time pause are separate
operations. This candidate supports the ordinary executor and its compiled
Polygon scenarios. The current held-session companion does not admit this action.

Reference stack quantity requires the owner DevBench fork's `quantityItems`
native field; a PlaceAtMe requested count is never substituted. Papyrus reports
numeric form types, so requested four-character type checks use inspect refs.
Base plugin/local identity is read from the actual base and installed mod name,
not copied from an expected item. The legacy path rejects light/dynamic bases;
the opt-in [runtime fixture candidate](runtime-fixtures.md) reads actual dynamic
base/source identity through the owner DevBench fork. Effective subject settings
and assignment counts use [native state bindings](subject-state-provider.md).

For a static record in an active full ESP or ESM, opt into the strict read with
`world.read` and this request.

```json
{"observation":"form.identity","requireFullPluginIdentity":true,"form":{"plugin":"Example.esp","localId":"000800"}}
```

The result includes `form.plugin`, `form.loadIndex`, `form.localId` and
`form.runtimeId`. The executor reads the typed `GetModByName`, `GetModName` and
`GetFormFromFile` replies within the same step deadline. It compares the whole
ASCII filename case-insensitively and verifies both the full load index and the
24-bit local ID in the returned FormID. An optional `form.type` check reads the
type for that exact runtime ID. These are sequential engine reads. Omit the flag
for the existing single lookup and its `form.runtimeId` result, including light
plugin lookups. The strict option has offline replay coverage.

Physical reach measures a local tracking-to-hand transform using three five-
centimetre pose offsets; a singular transform or excessive reach fails. This
requires separate live qualification of geometry and control routing. Fixed
poses are issued input, not proof of reaching a pouch/mouth. Publication retains
the existing30second bounded lease across intervening reads, with explicit
release/next action and guardian ownership checks. It is not a driver ACK.

A platform can explicitly prepare open hands at configured
controller_start_positions_metres after common gameplay readiness and before
subject steps. This lets a floor fixture begin with hands near the floor rather
than spend its bounded reach lowering from a chest-height default. The actual
subsequent movement remains measured and bounded by the observed body workspace
and the original operation deadline. The initial pose and configuration are separately pinned/qualified;
there is no hidden pre-positioning inside a bounded reach or assertion waiver.

For explicitly configured automatic controller initialization, the common stage
checks the owned game, enables normal player controls and verifies movement,
fighting, looking and activation before publishing the initial pose. Controller
actions observe window ownership and the configured virtual-driver policy. A measured reach adds a
neutral interval and actual menu/HIGGS CanGrabObject observations before its one
grip transition. After the requested hold it logs the actual held reference;
failed acquisition records tracked input only after that interval, since reading
controller state may dispatch callbacks. Focus/readiness/publication do not
replace the subject's subsequent exact-reference assertions. This repair is a
candidate until live qualification proves its behavior with the pinned platform.

Gameplay checks request native menu flags through menu list includeFlags=true.
An open custom rollover name alone is not a blocking dialog. Actual pause/modal/
freeze flags block; cursor/menu-context ownership blocks a non-always-open menu.
Missing/unavailable/inconsistent flag records block conservatively. No unknown
menu is dismissed or permitted by a name whitelist. The new menu provider and
this classification still require a live pinned qualification before dispatch.

`hand.continuousHold.seconds` represents the elapsed interval of bounded samples
with the same exact HIGGS reference. Each sample rechecks lifecycle continuity;
more than0.5seconds between samples fails. The response retains every sample,
maximum gap, sampled basis and unobservedIntervals=true. This cannot prove the
absence of a drop/regrab between samples. An operator must not qualify it for
a subject requiring an atomic uninterrupted hold event stream. Missing physics,
contacts or final solver data remains unavailable, never an empty collision set.

The backend does not qualify itself, install/stage tools, load worlds, dismiss
menus, modify a source profile, release queue work or declare mod acceptance.
The new regressions verify missing identity/quantity, lifecycle invalidation,
one-time fixture mutation, bootstrap/deadline gates and read-only polling.
Live platform qualification and a conducted subject test remain separate facts.


Physical small-bottle approach keeps a candidate hand-node stand-off of12 game
units behind and10 above the observed reference. The earlier7/7 candidate pushed
the dynamic bottle before its grip edge in run20261007-105504-b826e7. This is
platform geometry, not a measured palm transform or selection acknowledgement.
Keep dynamic reobservation, small increments and exact HIGGS held-reference
assertions. Live qualification is required.

Pose-and-grip motion interpolates rigid device poses in increments at most.01m,
with a50ms minimum settling interval. Previous controller buttons stay held during
the motion; requested grip changes occur at the endpoint. The original absolute
operation deadline and final pose/hold assertions remain mandatory. This avoids
teleporting a held object with a.9m hand jump; interpolation alone is not proof
of retained HIGGS ownership.

Candidate `world.read` observation `form.alchemy` accepts a plugin/localId form
selector and requires actual ALCH type. It reads native Potion IsPoison, IsHostile,
IsFood, GetNumEffects and each effect's identity, magnitude, area and duration,
plus MagicEffect hostile/detrimental flags (1/4). At most32 effects are supported;
missing/wrong-typed values fail, never become false flags. `alchemy.effects`
contains index/runtimeId/detrimental/hostile/magnitude/area/durationSeconds.
`hasDetrimentalEffect` is the OR of actual effect flags, distinct from potion
poison classification. Requested names/types never substitute for these values.
These are sequential read-only queries, not an atomic form snapshot. Raw provider
responses remain in normal logs. Qualification must verify real healing, poison
and incompatible-effect identities before any subject filter test.

The next candidate supports `create_fixture_reference` quantityItems5 through
one native DropObject after adding exactly5to attempt-owned player inventory.
Actual GetItemCount must observe the staging delta and restored baseline. Native
inspect refs must observe quantityItems5on the returned single exact reference
before placement; no PlaceAtMe5or requested quantity substitution is accepted.
Mutations are never retried; split/null/incorrect-count results fail fixture
preparation. Only1and5are currently supported. `hand.held_item` now requires
actual native quantity on the sampled held reference and exposes
hand.quantity.items; HIGGS splitting a stack is visible, not hidden. This is a
sequential observation, not uninterrupted holding proof. Both changes require
new live qualification before the operator may deploy them.

When a route requires focus and the game loses it, Autotest releases active
controls once and pauses publication. It waits up to 30 seconds within the
current deadline for the player to return. It never requests activation.
Neutral startup can continue after a verified return. Interrupted actions
fail without replay. Virtual file-driver control supports background input
with `allow_background_physical_vr` enabled. No desktop input is implied.

Game startup notices are handled through the owned DevBench menu queue.
The entire visible prompt and all its button labels must match the native
identity, directly or through a single strict Windows-1251/UTF-8 conversion.
A stale view requires proof of the previously closed dialog plus a single
stable current native target. Unknown choices stop the run.

Owned save/load candidate requires explicit allow_owned_save_load:true. Before
launch the common executor writes an absolute sLocalSavePath only in the owned
test profile Skyrim.ini. Every operation verifies the loaded native setting
matches that exact owned directory, rejects links/foreign profiles, and never
accepts a caller-supplied path or save name.

`input.perform` save_game/load_game take saveTag and scope:
owned-disposable-profile. Save tags are unique per attempt (limit8), names are
attempt-derived, and mutations execute once. Completion requires a fresh
contiguous SKSE saveGame event and a stable valid ESS/SKSE pair; Windows hashes
use exclusive read handles to reject concurrent writers. Evidence records native
event plus quiescent bytes, not an engine atomic save transaction. save.state
exposes completed, ownedByAttempt, essSha256, skseSha256. Changed generated bytes
fail before load. Both files remain archived in the attempt-owned profile.

Load invalidates existing tags before its one request, then requires ordered
unique preLoadGame/postLoadGame, same process identity, and the common executor's
quiet gameplay readiness and controller initialization. Old tag names cannot be
reused later in the attempt. lifecycle.state with afterSaveTag exposes worldReady,
pidChanged, generationChanged, oldReferenceTagsInvalidated. Generation denotes
observed native load transition plus executor epoch, never an atomic producer
generation. All nested common-readiness calls retain the action deadline.

Same-process save/load and the later restart_game extension each need separate
live qualification. No save/load capability is qualified by non-game tests. Operator must
qualify actual saved/restored inventory, generated hashes, ordered lifecycle,
common readiness, tag invalidation and full environment restoration separately.


Observed-body incremental reach candidate (owner-directed policy revision):
maximumReachMetres is retained as a legacy request field and logged, but no longer
acts as a cumulative travel cap from the hand's previous pose. A0.7m move can be
normal if both endpoints are in the avatar's workspace. This change requires a
new qualified platform; do not rewrite retained orders/packets. The new source
uses one Observer task per sample for exact target scene transform, the loaded
third-person upper-arm/forearm/hand chain for the body workspace, and the
first-person hand for the actual HIGGS palm and motion feedback. First-person
arm origins follow the controller and cannot anchor a body workspace. Missing
third-person nodes stop; there is no fallback to the floating first-person arm.
The reach repair retains the existing radius formula and needs separate native
qualification, including a return from a high hand pose to a second floor item.
The body-slot carry/withdrawal candidate now applies the same TP workspace
separation, with its own native wand metric qualification described above.
Native local model bounds are
transformed by observed row-major rotation/scale/translation, consistently for
approach and final pregrip validation. Missing nodes, units, handles, generations
or transforms stop before Grip; no fallback to guessed Euler angles or origin.

The generous shoulder-relative workspace radius is twice the observed arm-chain
length plus0.2m, capped at2m; invalid/extreme segment lengths stop. It allows
bending and VR-avatar variation and is not anatomical inverse kinematics. Each
motion increment is at most0.01m; unchanged absolute deadline,256increment hard
limit,5seconds without actual hand movement, native menus and exact HIGGS held
reference checks remain. Body workspace and incremental motion are candidate
observations until actual game qualification; input publication is never Grip
consumption proof. Reference reach calibration still uses three0.05m tracking probes;
the body-slot candidate uses the independently observed0.025m native wand probes.

Low reference reach may physically lower the HMD in1cm vertical increments when
the actual body workspace rejects a target below the shoulder. This requires
both actual HIGGS hands empty and both controller inputs neutral; it never
releases an existing grip or changes the other device poses. Each publication
must produce observed native HMD consumption before another increment. Skeletal
head response is separately observed; a1cm input need not move that bone by3mm.
Actual shoulder-to-target progress is required within5seconds across the bounded
increments; publications cannot renew that timer. Missing consumption,
lateral/extreme body response, invalid arm
geometry or five seconds without shoulder-to-target progress stops. The existing
action deadline applies; total HMD lowering is at most0.75m and observed head
height above the player's current origin must remain at least0.6m. There is no
implicit stand-up afterward. Palm approach remains1cm feedback motion with the
unchanged body envelope; no object relocation, direct grab or guard enlargement.
This posture candidate needs a new separate native qualification. A published
HMD frame alone does not establish crouching or an acquired reference.

HMD input consumption is measured relative to both unchanged native wand origins
in the same Observer sample. Skyrim may translate the entire VR rig vertically;
raw skeletal-head displacement cannot represent the requested tracking step.
Both wand deltas must agree within5mm; the existing HMD differential motion
limits remain. A common vertical rig shift freezes further input until actual
body motion settles under the original deadline. Player origin must stay within
5cm and actual cumulative head lowering is additionally capped at0.75m. Actual
Actor.IsSneaking is recorded separately; an observed common shift alone does not
prove its cause. Missing/mismatched rig data or an unsettled transition stops.
The native input-consumption wait remains2seconds. A proven common rig transition
gets a separate fixed5second read-only settling window measured from the same
publication, capped by the original action time remaining. Neither deadline is
renewed per read, and no input is published while waiting. Actual IsSneaking is
recorded at transition detection and after settling; it does not replace pose,
height, input-consumption or world-continuity evidence.

Disposable fixture references receive separate20-game-unit-spaced initial slots
in a heading-rotated4x4 layout. One native spawn/drop and one initial MoveTo per
reference are retained. No item teleport or directGrabObject is used during
physical reach. Physics can move these objects after placement; stability is
not reachability. The next actual body/target sample is authoritative and rejects
an extreme target. Separate slots reduce initial overlap; they cannot guarantee
no contact or prevent inherited DropObject velocity.


Palm-cast targeting successor: qualification03 proved physical approach but the
actual HIGGS held reference was a neighboring wrong-effect bottle. The12/10
stand-off above is superseded. physical_grip_geometry is a pinned provider
configuration with palmPositionGameUnits[3], palmDirection[3] and
nearCastDistanceMetres. Obtain these from the actual winning HIGGS INI and pin
that input/source recipe in the platform. Runtime GetSetting(NearCastDistance)
must match; the executor never writes HIGGS settings. The HIGGS constructor
captures palm position, while hand rotation/scale come from current observed
first-person skeletal transforms. Left-hand X is mirrored as in HIGGS.

The next desired hand-node position puts the model-bounds center at the
configured palm near-cast endpoint. Conversion of cast metres to game units uses
the measured tracking Jacobian rather than a guessed70constant. Reobserve and
move incrementally; the cast model is not an acknowledgement of HIGGS selection.
Exact HIGGS held identity and native stack count remain mandatory afterward.
Missing geometry fails preparation/action instead of using the old stand-off.

Do not invoke DevBench input.observe between Grip and subject assertions. It can
dispatch controller callbacks and change the very state being tested. A mismatch
logs actual GetGrabbedObject identity and existing published/raw Observer data
without another controller read. This prevents diagnostics from erasing a
wrong-reference acquisition before the test observes it.

MO2 virtual-save successor: MO2 can override the prepared absolute setting with
`__MO_Saves\\`. A post-launch external nonce file was not visible during actual
qualification03, before any game save mutation. The successor stages a fresh
nonce copy of the pinned valid fixture ESS before launch. With owned local
saves/settings enabled, the game's default directory must enumerate that exact
nonce and successfully read its header. The owned copy/hash/path and expected
logical directory are rechecked before saves/loads. The probe is retained in the
archived attempt profile as evidence; it is never loaded. Generic relative paths
still fail. This attests observed USVFS mapping, not atomic filesystem ownership.
Original/global saves must remain unchanged and actual generated pairs must
still pass event/hash/completion checks. This successor needs game qualification.

`object.perform` tag_held_reference captures an already held actual reference,
bracketing an Observer runtime handle/session/load-generation read with native
HIGGS held-reference reads. It never spawns/grabs or assumes the drawn item is
the old seed. New tags cannot reuse existing/invalidated names. Later use checks
the captured incarnation, rejecting the same recycled formID with another handle
or changed session/generation. These sequential samples cannot prove continuity
between reads. Actual drawn-item qualification is required before deployment.

Owned game-only restart candidate uses the same input.perform scope/saveTag and
requires an already completed owned save pair. It releases controls, invalidates
old tags, preserves a separate before-restart log segment, requests one owned
game exit and one SKSE launch through the unchanged MO2 instance/profile. Only
the exact owned game may be forcibly stopped after its graceful deadline; foreign
processes block the transition. SteamVR/MO2/profile are not restarted. Fresh
matching process identity, DevBench frames/task queue, the common startup screen,
native save mapping, ordered load events and common quiet gameplay readiness
must all complete before another subject action. The original action deadline
is retained; the guardian's durable expected-exit window is <=180seconds and
never disables runner/deadline recovery. Incomplete transitions cannot replay;
the restart budget is derived from the exact frozen scenario before setup. Each
declared restart step owns one durable slot, including future settings-variant
steps only when their own implementation is supported. The next exact step and
unchanged scenario must match; replay, skipped slots, incomplete transitions and
an eighth restart in a seven-restart scenario fail before exit/relaunch. No budget
grants launch authority or extends a deadline. Every reserved segment is retained
and required by final collection; a missing segment fails collection independently
of safe restoration. Historical two-segment recovery remains supported. Restart,
saved inventory recovery, process
identity change, log segmentation and final restoration require live qualification.

Every owned lifecycle poll retains its raw response envelope with exact process,
requested cursor, load ordinal and restart ordinal before validation. Completed
loads preserve their ordered native event pairs and world epoch in append-only
attempt history and a completion journal record; later loads do not overwrite
earlier proof. Restart history also retains its matching load transition. A queued
or incomplete operation cannot be replayed. The SKSE loader has its own process
role and never counts as an actual Skyrim VR process.

Common readiness reads actual native menu flags, never a HUD-only menu-name
allowlist or image classification. Nonblocking overlays may remain open. It
requires an actual loaded player, nonempty matching world cell and eight quiet
seconds. Known startup notifications use their existing identity-checked native
answer path. In an already loaded world, known navigation gates (Console,
TweenMenu, Journal Menu, InventoryMenu, MagicMenu, MapMenu, StatsMenu,
FavoritesMenu) get at most one native hide request per readiness transition.
Verify closure, then restart the quiet interval. Unknown choices, unavailable
flags, main menu, loading and character creation are never generically hidden.
Physical actions check this common recovery before motion and again before Grip;
the original deadline and reference-generation checks remain. Reads never trigger
recovery and subject actions are never replayed. Game qualification must include
an intentionally opened navigation menu and actual successful physical action.

Before a game-only restart relaunch, enumerate and log exact residual processes.
Wait up to eight seconds for an already owned SKSE loader to exit naturally,
request one graceful close, wait three seconds, then permit termination of that
exact owned identity with creation-time recheck and four-second confirmation.
Foreign/unidentified/reused identities or unexpected games block relaunch.
All waits use the original action deadline. No other launch-chain process is
adopted or stopped. This repair requires live restart qualification.

An enumerated process may already have exited before its native identity read.
Unavailable identities trigger read-only bounded resampling, never ownership
inference or termination. Relaunch still requires the entire game/loader list
to become empty. A later readable foreign/reused identity blocks immediately;
an unreadable entry that persists beyond the wait blocks without any mutation.

Common startup and quiet-world reads may wait when the exact pinned DevBench
pre-execution timeout says a queued task was abandoned before starting. Supported
reads are inspect state/scene, menu list/describe and Papyrus describe. Retain
every failure and require an actual successful response within the original
deadline; cap the first postrestart task-ready observation at35seconds. Generic
HTTP504, started-task timeout, arbitrary server/transport failure and all
mutations remain terminal. This is a readiness wait, never a repeated launch,
load, button, answer or subject action. Eight-second quiet-world confirmation
still follows the successful native reads.

After a completed owned load, generic hand reads and newly captured held tags
use that load's current process, world generation and contiguous lifecycle
cursor. They do not require the invalidated old probe reference to become live
again. Old tags remain removed/invalidated. A later load, event gap, unreadable
stream, mismatched process/epoch or incomplete transition rejects the guard;
an observed invalidation is retained so it cannot be adopted by another read.
HIGGS hand reads and held tagging remain bracketed by lifecycle checks. Once a
fresh fixture binds a new probe, its existing creation-time lifecycle guard is
used. This is sampled sequential evidence, not an atomic world snapshot.


Common bootstrap checks are executor evidence, separate from subject checkpoints.
A newly recorded bootstrap check carries provenance with schemaVersion1,
component="skyrim-autotest", stage="bootstrap", role="tooling", the exact native
runId and a unique per-run checkId. It appears in state/result checks and a matching
executor-check event (name/result/provenance) in steps.jsonl. Consumers verify the
pinned same-run state, result and event before classifying auxiliary technical
coverage. The name or provenance flag alone is not proof. A technical check never
establishes subject start or subject coverage. Legacy artifacts stay unchanged;
missing corroboration remains unknown rather than silently becoming a tool pass.

## Initial world continuity

The common bootstrap records its own initial-world transition before any scenario
action. A pinned save requires one contiguous ordered native pre/postLoadGame pair;
New Game retains the verified native main-menu/loading/cell transition, and a
cell bootstrap requires a fresh native cell-loaded event. Settled native gameplay,
the exact owned process identity and a retained lifecycle cursor establish the
executor world epoch. This is separate from later owned-save transitions and does
not spawn a probe or reload a save merely to enable world observations.

The world guard accepts this completed initial epoch while keeping stream gaps,
later loads, process changes and incomplete transitions terminal. A subsequent
owned-load attempt cannot fall back to the original bootstrap epoch. The epoch is
an executor continuity guard, not an atomic engine generation contract.

Body-scene node origins use their actual finite world translation. Head clearance
and the observed arm chain do not rotate a local offset, so their unused node
rotation is not treated as a prerequisite for those position observations.
Slot centres and palm offsets still validate the full rotation/scale before
applying local coordinates. Raw matrices remain unchanged and retained; this
does not normalize skeletal animation data or weaken controller pose validation.

Physical driver publications checkpoint their leased frame/owner and exact
publication token in a compact, atomically replaced `input-state.json`. They do
not rewrite accumulated subject results for each motion increment. Recovery
validates run/runner identity and merges the newest input/heartbeat checkpoint
only when it is newer than the complete state. This input checkpoint never
refreshes the guardian's heartbeat health; heartbeat failures remain terminal.
Driver events retain publication metadata and synchronous durable logging.
Timed withdrawal still uses its original monotonic deadline, at most 1cm steps,
body/head guards and no replay; transport overruns stop and record the actual
step, elapsed time and publication. An ACK alone is not observed game behavior.

The external adapter manifest/DLL/protocol/build pins are verified before any
setup mutation and rechecked before installing the adapter. A missing build
therefore refuses without changing the profile, plugins or SteamVR driver.
Recovery of historical interrupted pre-launch staging also recognizes the exact
intermediate DLL from the pinned upstream archive, only with no owned processes,
launch intents, game or hardware frame and a hash-matching archive/member. All
ordinary snapshot, client identity/module, graceful shutdown and restoration
guards remain enforced; arbitrary driver bytes cannot authorize client shutdown.

## Aiming the SE gameplay camera

`se-gameplay look-at-fixture` uses the regular first-person camera and
requires `referenceTag`, a unique `actionId` and `maxPulses` from 3 through 32.
The executor calibrates each relative mouse axis with a small native
input-poll pulse and fresh observed camera movement. It steers in bounded
increments and requires two fresh native crosshair samples of the same
target handle. A target whose crosshair is already verified needs no turn.

For a full path from placement to ordinary pickup, use the
[off-axis QASmoke candidate](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/se-aim-pickup.scenario.json).
The fixture can set `yawOffsetDegrees` and `pitchOffsetDegrees` within
the validated placement bounds. `pickup` with `nativeAim:true` rechecks
the actual crosshair and requested fixture incarnation before the mapped
Activate pulse. The inventory delta and world reference readback establish
the acquisition. `attack` with `nativeAim:true` applies the same exact
selection check before recording input intent and again immediately before
dispatch. With `requireEngineHit:true`, the last observation and the native
attack share the hit capture deadline. Qualification also requires the matched
event and health readback from that exact target.

Use the [combined DevBench 1.36 recipe](devbench-136-se-combined.md) and
build `AutotestSELookObserver.dll` from `native/observation/SELookObserver.cpp`
using the [standalone observer build recipe](owned-snapshot-example.md).
Use target name `AutotestSELookObserver` and keep its neighboring headers.
Pin both actual DLLs as `se_look.devbenchSha256` and
`se_look.observerSha256` in the SE operator configuration. This candidate
uses Skyrim SE 1.7.104.0. Movement, hit and aim witnesses in one profile
must select the same DevBench binary. Stage the independent observer through
the standard profile and plugin pins.

The target bound is a steering measurement. Occlusion or a competing
reference can prevent selection, in which case the step preserves the
observations and stops within its budget. Inspect `seLookAttempts` for
each input and observed response, and the native observer nonce and scope
in the original journal. Live camera response and pickup with these exact
DLLs need independent gameplay qualification.
