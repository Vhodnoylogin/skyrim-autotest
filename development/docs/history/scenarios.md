> Historical reference. For current commands see the [native guide](../native-actions.md).

# Scenario and order contract (schemaVersion 1)

For a mod-owned, versioned test manifest, use the [test extension ABI](test-extension-abi.md).
Its steps share the executor's world, deadline and evidence, and resolve only
operator-approved native calls and disposable NPC fixtures.

The optional `native14` read requires the [private VRIK test adapter](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/source-tree.md#private-test-adapters).
See `native14-live.md` in its directory. It uses the common owned gameplay
session, configured module pins, finite deadline and mask-checked measurements.
It does not move startup handling into a mod scenario or qualify a platform by
being syntactically accepted.

For a flat-game scenario, `config-check --scenario <file>` also returns
`seFixtureBudget`. It checks literal `se-gameplay` fixture and attack steps
before startup. `maxFixtureTags` is8, shared by pickup and combat creation tags
within **one fresh executor attempt**. Duplicate tags and a ninth creation are
refused. Each controlled attack needs an earlier combat tag in the current
world and `maxAttacksPerCombatTag` is1. A second declared attack on that tag
cannot turn into a new attempt at an uncertain input.

The report includes `plannedFixtureTags`, `remainingFixtureTags`,
`plannedAttacks` and `unusedCurrentWorldCombatTags`. These are projections of
the declared scenario, not current engine actors or proof of successful future
actions. `unusedCurrentWorldCombatTags` contains only newly created combat
tags that remain usable after the final declared world transition and have no
planned attack. Owned save loads and game restarts invalidate old targets;
they **never replenish the retained tag budget or permit a tag to be reused**.
Saving alone does not invalidate a target. A new executor attempt has its own
budget, independently of restart slots and launch authority.

The ordinary full SE qualification declares one pickup fixture, one combat
fixture and one attack:2tags,1attack and6remaining creation slots. Its save load
invalidates both old tags, so no unused current-world combat tag remains.
Independent plugin/NPC fixture APIs have separate ledgers and are not counted
as controlled SE combat targets. The optional interactive phase follows the
declarative scenario; its future commands are outside this projected report.
`review-plan` reviews declared behavior coverage and time, so use this concrete
scenario/configuration check alongside that planning advice.

Typed native return checks use a separate assertion, for example
`{"path":"returned","type":"string[]"}` or type `boolean`/`number`. Arrays
validate every element; booleans never coerce strings/numbers, and `number`
requires finite JSON numeric data (it does not distinguish a Papyrus float from
integer notation). Verify the live declared function signature separately, and
assert actual values/effects independently. Typed transport is not mutation or
render evidence. Supported types: null, boolean, integer, number, string, array,
object and primitive boolean[]/integer[]/number[]/string[].

`startMode:"new-game"` selects the identified NEW item in the game main menu
and verifies the confirmation. Fresh, ordered events establish main-menu closure,
loading start and arrival in the first playable cell. SE also requires
`se_new_game_ui:true` and the actual native `newGame` lifecycle event.

Omit `cell` to begin the scenario where New Game or the installed alternate start
places the player. Sampled readiness must identify the same playable cell during
the final settling interval. Set `cell` to request a destination after initial
readiness. The executor skips the transfer if the player already arrived there.
New Game and a pinned save `fixture` are mutually exclusive. Built-in VR hand and
mobility probes still require a cell.
Known startup notifications are classified and unknown dialogs retain their
exact text/buttons before stopping. Character creation remains a readiness gate.
The common executor records `startup-waiting-for-input` for a blocking message
box; a responsive API does not clear that gate. Known notifications require a
matched current identity and observed closure or exact native queue progress
after one answer. A retained GFx view is accepted only when it matches every
label of a previously proved closed dialog and one rechecked current native
notification. This does not establish the appearance of a rendered frame.
The stock VR and inspected Unobtrusive UI start-menu layouts are supported by
explicit live NEW-token/state checks; unsupported layouts fail before activation.

For a mobility probe, `controllerJumpRequired:false` keeps the physical jump
candidate's measured failed/passed result but does not terminate the scenario
for that optional diagnostic. Do not declare it among required order checks in
that mode; keyboard jump and physical controller jump remain separate evidence.
The inventory probe selects its exact owned fixture through the actual enabled
activation-hand aim. The loaded button can belong to the secondary hand while
`bActivateWithBothWands` forbids that hand; this incompatible configuration must
not be counted as functioning interaction. Selection and input identities are
recorded separately. `activationHandFixture:true` explicitly permits our self-test
to enable that one runtime setting for pickup, observe it, target the actual
secondary aim, and restore/verify its original value even after a partial apply
error. It defaults off, does not save INI files and is not a mod-order startup
transition. Record this fixture scope in the order and verdict; it does not prove
the unchanged original mapping/configuration supports secondary activation.
`activationHandStartupFixture:true` additionally sets this value in the run's
owned copied-profile Skyrim.ini and SkyrimPrefs.ini before launching, with
before/after hashes. It requires `activationHandFixture:true`; original profiles
are never targets. Ordinary restoration/archive/removal ends that fixture. Use
this explicit self-test scope when the native picking pipeline needs the setting
at startup, and verify loaded state instead of assuming hot INI changes rebuild it.
Pickup requires the exact live fixture handle before dispatch, a leased
physical press and neutral release, an inventory gain of one and an observation
that the same fixture is no longer loaded and enabled. `recordPickupInput:true`
also requires the recorded down and up for the loaded engine mapping. The
raw event bus confirms delivery to that bus. The inventory and world reads
establish the observed effect. See the [direct Activate qualification](vr-pickup.md)
for the optional test binding.
`recordPickupHandlers:true` is a diagnostic for the hash-qualified VR1.4.15
engine only: it reads fixed input-handler tables and at most80KiB of their code
from the unchanged owned process into external run evidence. No callbacks,
hooks or memory writes occur. Analyze the retained data offline; code presence
is not proof that a handler consumed the input. Exact-vtable-guarded runtime flags,
target handles and physical routing code are collected outside the active pulse.
Raw memory samples are separate from the atomic world observations.

A generic scenario contains `name` and nonempty `steps`. Each step needs `name`,
`tool`, `args` (object), a finite `timeout` in (0,180] seconds (default20), and
`assert` rules. Omit `poll` for a single attempt or set it to the JSON boolean
`true` or `false`. Strings and numeric flags fail scenario validation.
`observe:true` allows an explicit observation-only non-polling
step; the whole scenario still needs at least one non-driver assertion.

Each assertion has a dotted JSON `path` (numeric list indexes allowed) and exactly
one of `equals`, `contains`, `min`, `max`, `type`, or `exists`. Bounds require finite
numbers, not booleans. A missing path fails; `exists` checks a present field's
non-nullness. Engine tolerances must be explicit in the test's chosen bounds.
Array membership (`contains`) and `equals` compare JSON booleans separately
from numbers, including in nested arrays and objects. For example, `[1]`
contains `1.0` and fails a check for `true`. On strings `contains` checks a
substring. On objects it checks a key. These rules apply to evidence prerequisites
and subject assertions. `exists:false` retains the established
present-but-null contract; it does not assert that a missing provider/path means
an absent world object. Every tool request, including health and legacy tools,
shares the enclosing step's absolute deadline; an exhausted health check cannot
be followed by a mutation.

Set `"guardWorld": true` on an ordinary read-only polling step that must stay
in its current owned world. The executor reads the original DevBench event
stream around each poll, keeping its cursor as traffic accumulates. A missing
range, reset, changed owned process or load/New Game interrupts the step
without accepting that observation. Use the option only after gameplay
readiness and for polls that expect the same world throughout. It shares the
step deadline and preserves the original event envelopes in the journal.
The provider must still retain every event between reads. Extension sampling
already has separate world checks.

Use optional `requireEvidence` when a provider can return a valid reply without
observing the domain needed by a subject assertion. It accepts 1 to 16 rules
with the same syntax and paths up to 256 characters. For example, put
`{"path":"render.available","equals":true}` in `requireEvidence` before
asserting a value from the captured frame. All prerequisites must hold on the
same reply before the executor checks `assert`. An unmet prerequisite preserves
the reply and records `evidence_unavailable`. The outcome is inconclusive.
A valid observation that disagrees with a subject assertion records an
assertion failure. Prerequisites do not count toward required assertions.
Existing read-only polling may wait for evidence or for the asserted value
within the original deadline. The final timely observation determines which
condition remained unresolved. Archive verification rechecks the same rules.

```json
{
  "schemaVersion": 1,
  "name": "Owned world is readable",
  "steps": [
    {"name": "state readable", "tool": "inspect", "args": {"kind": "state"},
     "timeout": 20, "poll": true, "assert": [{"path": "", "exists": true}]}
  ]
}
```

Tools other than `driver` route through the fresh owned game's DevBench endpoint.
Choose fields from that installed API's actual structured response. `poll:true`
is allowed only for inspect, menu list/describe, input status/capabilities and
local driver status. Tool errors fail immediately except one bounded case:
polling an `inspect` `world_observer` snapshot may repeat a structured
`ok:false,outcome:"abandoned_before_start"` read. This means the producer did not
start that read; each response and retry remains in the session log. Discovery
(`action:"capabilities"`), mutations, unknown HTTP/tool errors and reads already
started are never automatically repeated. All attempts share the original step
deadline; a late positive result still fails. Assertions are based on returned
data, never inferred from requested actions.

Stock Papyrus reads `Actor.GetRace` and `GlobalVariable.GetValue` can also
poll with `guardWorld:true`. Use `action:"call"`, `args:[]` and a literal
`self:{"form":"0x00000014"}` with the FormID of the actual actor or global.
The full reply is retained, including advisory `blockedBy` menus. The
executor counts a read only after the same-world check and a typed
`called:true` result. An unavailable reply stops the step. A valid value
that never matches the assertion reaches the assertion deadline.

For VR, `place_fixture_reference_in_hand` and `hand.held_item` require a measured count by default. When testing physical grip alone, add `"requireQuantity": false` to the request. The executor still checks the exact held reference and native base between two HIGGS samples. An unavailable count yields `hand.quantityStatus = "unavailable"` with no `hand.quantity.items`. Never use that result to assert a stack size or inventory transfer. Add `"requireHandle": true` for a loaded World Observer reference with a session, generation and runtime handle.

Only `pose_and_grip` can move an already occupied hand while `WSActivateRollover` is the only prompt beside the HUD. Both menu observations must agree, with no message box, the same loaded cell, advancing game time and matching HIGGS reads for that hand. Official DevBench exposes blocker names rather than individual flags. The evidence explicitly records whether flags were available. This exception does not open or dismiss menus.

Declare native screenshots as explicit scenario steps. Use `tool: "capture"`, `kind: "native"`, `cleanup: true`, a unique checkpoint and a fresh absolute `outDir` outside the game. The same precautions apply to automatic native fallback. The game first writes a numbered file in its own directory, even with an external output directory. The runner sets an isolated counter in the disposable profile and holds read-only Windows locks on existing images in the game root and its Screenshots directory until shutdown. Keep the default screenshot basename. A capture result is useful for review only after checking that the requested frame, camera and UI were actually captured.

The built-in `vr-hand-probe` has a separate test-cell readiness wait after its
one-time `coc` command. Only that `inspect kind:scene` wait may repeat HTTP
500/502/503/504 responses from `api/tool/inspect`, or a structured scene read
with `ok:false,outcome:"abandoned_before_start"`. These responses are candidate
readiness failures, not a diagnosis of the server. Each keeps its status/body
or structured result in the log. All attempts share 90 seconds, including
owned-process health checks; a late response cannot pass. Matching scene data
must then remain stable for more than four seconds, with errors or a different
cell resetting stability. Persistent failure stops and restores the run.
Health/identity errors, transport loss, malformed responses and other tool
errors remain terminal. This exception does not repeat `coc`, loading, scenario
assertions, or a whole run, and does not apply to generic scene assertions.

`tool:"driver"` supports:
- `args:{"action":"status"}`: local publication state; no hardware ACK.
- `args:{"action":"release"}`: zero pressed/touched/axes, preserve pose.
- `args:{"action":"publish","holdSeconds":1,"frame":<full frame>}`: finite
  lease (0,30] seconds. Each hmd/left/right role has a 12-element row-major 3x4
  absolute rigid pose matrix with translation in metres. Left/right additionally
  have controller `{pressed:<uint64>,touched:<uint64>,axes:[[x,y],...5 pairs]}`.
  The file backend currently maps Vive grip(bit2), trackpad(bit32), trigger(bit33)
  and axis0 X/Y, axis1 X trigger. Extra abstract axes are not qualified controls.
  Matrices require orthonormal positive-determinant rotations; axes stay[-1,1].

Frame publication must be followed by actual game/mod response assertions.
The guardian maintains the frame only while the owned runner remains healthy,
and releases controls at lease expiry within the next one-second heartbeat.
A 0.1-second lease therefore does not promise a precise 0.1-second pulse. The driver's file-reader lease separately
expires after5seconds if publications stop.

A physical integration scenario uses `kind:"vr-hand-probe"`, safe `cell` editor
ID, optional `object` base FormID, `button:"grip"`, `runtimeHiggs` and an authorized
fixture `{saveStem,essSha256,skseSha256}`. Copies are loaded in the isolated
profile; originals are never written. `poseOnly:true` is a narrower motion probe.
`postSteps` runs ordinary declarative steps after a successful `vr-hand-probe`
or `vr-mobility-probe`. The probe owns its main actions. Use `steps` for a
generic scenario. Only structured state variables are substituted into args.
`{"$state":"id"}` refers to the run. In a direct hand probe,
`{"$state":"probeObject"}` refers to the exact spawned reference. It remains
live through the continuation until shutdown or a world transition invalidates
the binding. The mobility probe disposes of its grip fixture before its
continuation. Dynamic references must be acquired afresh after loading.
Typed substitutions validate contiguous DevBench lifecycle events; event gaps
and unreconciled racing head counters invalidate the reference. Explicit game
loads, arbitrary console execution and known Papyrus world-changing functions
in postSteps invalidate it before mutation. Literal manually copied FormIDs do
not receive this typed-variable protection; never reuse them across a load.
Lifecycle validation and a subsequent request are separate operations; they do
not provide a producer-side atomic generation token for mutations.

Example post-step: inspect world_observer with
`{"kind":"world_observer","physics":{"refs":[{"$state":"probeObject"}]}}`.
Use the provider's actual capability, availability, phase, generation and event
sequence fields for assertions. A collision object or changed bone position is
not a raw contact. Physics transport uses the provider's declared metadata and
is not hardwired into the executor.
For a positive touching assertion, require a current-generation callback record
for the exact body/reference with signed separation <=0, speculative=false and
disabled=false. Arm the collector before contact-producing motion, inspect its
drop/gap/busy metadata and retain events. Speculative proximity alone is not
touching; empty collection is not absence of contact. Even a touching callback
does not promise the final solver impulse, settled state or deterministic timing.

Orders contain schemaVersion1, unique id (`[a-z0-9][a-z0-9-]{0,79}`), owner,
subject, profile and scenario (relative to the order file). Submission pins the
scenario hash; changes require a new id. Ordered -> running -> reported is the
local queue lifecycle; explicit owner acceptance may close a reported order.

## Explicit background physical VR testing

`kind:"vr-mobility-probe"` is a bounded diagnostic for minimal worlds without
VRIK/HIGGS. It enters the named cell, samples game-accessed OpenVR left/right
tracking, tests one left-trackpad forward input and one right-trackpad jump
candidate, and records actual player displacement/height. Optional
`keyboardDiagnostics:true` separately tests W/SPACE through DevBench's owned
bounded BSInputEventQueue leases; these are not physical-controller proof.
Failed prescribed controls remain failed checks while other bounded diagnostics
continue, then the run fails with the complete mismatch list. Tool errors are
terminal. No scripted player movement or jump substitutes for observed input.

Optional `observer:true` records the current player. A single owned firewood
reference is placed in the measured hand-ray fixture; one loaded mapped physical press
is sent only if the actual crosshair selects that exact reference. Inventory
pickup is distinct from HIGGS holding. If the ray is unavailable/misses, pickup
is explicitly unavailable, with no activation sent to an unknown object.
`physicalGrab:true` additionally executes the existing QASmoke hand/grip/hold/
release probe and therefore requires its VRIK/HIGGS dependencies. With a pinned
fixture the common executor checks the copied files and deliberately reloads
them once for this separate diagnostic phase. It requires a new ordered native
load. If a cell transfer is needed, it dispatches one `coc QASmoke` and verifies
a fresh destination event and settled gameplay. Both phases keep their own
world-transition evidence. The grip probe uses the newly verified world and
creates its own reference. Minimal mode makes no HIGGS hold claim.
OpenVR tracking reads do not prove rendered hand animation. World probes use
engine units; tracking matrices use metres. Boolean scope options and safe cell
IDs are validated before launch. A fixture remains optional and pinned when used.
Common executor bootstrap runs before scenario dispatch. A scenario declares a
destination `cell`, a pinned save `fixture` or explicit `startMode:"new-game"`.
The executor implements startup UI.
After postLoadGame, a pinned fixture must reach stable gameplay before any
additional cell transition. If its observed loaded cell already matches the
declared target, skip `coc` and retain the normal target-cell/readiness checks.
The platform waits for the identified calibration menu in `VRPlayroom01`, sends
one bounded physical right-trigger press and observes the menu closing. It then
loads the pinned save once when provided, observes postLoadGame, selects the
declared cell once, and requires loaded scene data outside the playroom with no
calibration/main/loading/race menu or message box. Unknown UI receives no guessed
input. Readiness failures never replay load/input/coc mutations. The platform
logs `gameplay-ready` separately from subject assertions. `config-check --scenario`
and `run` both validate the declared startup source. Semantic owned-save
actions and observations require `allow_owned_save_load:true` in the operator
configuration. This common path still
needs live qualification; API responsiveness alone cannot establish readiness.
Before mobility mutations the executor verifies the required member and global
signatures including `ObjectReference.SetPosition(float,float,float)`.
For stock classes with object arrays the [DevBench files route](configuration.md#devbench-inputs)
reads PEX declarations through the owned game's Data view. Other providers
can supply VM descriptions. Missing or inconsistent required signatures stop
the action. An installed PSC source is insufficient.
The built-in physical mobility and hand probes also qualify a neutral frame
against the owned VR server before scenario actions. Driver acknowledgements
and neutral release receipts are retained separately from control effects.
Physical forward and jump evidence uses atomic samples of the same loaded
player, cell and native lifetime. Mobility therefore checks registration of
the core's native reader even when no separate snapshot step is requested.
Forward evidence measures net horizontal displacement. Jump
evidence measures the sampled height change under the declared candidate and
does not determine gait, heading or an animation's exact cause.

For the owned virtual driver (`driverBackend=file`, `inputBackend=driver`),
`connect` enables `allow_background_physical_vr` by default. An explicit
false is preserved. Existing hand probes may also set `allowBackgroundVR`
in the scenario. The executor observes the window without activating it.
Movement, exact-reference grip, stable hold, release and world presence
still need evidence. A paused game fails its response checks.

For the exact packaged VR full cycle, select background file-driver input with
`allow_background_physical_vr: true` in the pinned configuration. Keep the
scenario unchanged. The executor observes the same owned game without
requesting activation at mobility, startup of the grip fixture, and before the
grip input. Its archive binds those observations to the game and run and still
requires the original physical input and world evidence. It reports which of
the three samples had foreground. Owner handoff follows its own focus policy.
