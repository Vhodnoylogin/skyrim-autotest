> Historical reference. For current commands see the [native guide](../native-actions.md).

# Native Inventory observation for DevBench 1.36

The Autotest source includes a read-only Inventory probe for the exact
[DevBench 1.36 source and CommonLib checkout](devbench-136-arraydecode.md).
Copy the pinned source and its initialized submodules into a disposable
external build directory. The probe can also use a copy of the exact separately
prepared decoder repair. Keep the original checkout and installed plugin intact.
Use the [combined SE recipe](devbench-136-se-combined.md) if the same provider
also needs the persistent NPC and hit tools.

```powershell
python tools/apply_devbench_136_inventory_menu.py --source '<build>/source'
python tools/apply_devbench_136_inventory_menu.py --source '<build>/source' --apply
```

The first command reviews the pinned input and reports the staged hashes. The
second stages the owned Inventory source files, registers the read-only `inventory_menu`
tool and adds the optional `tapUi` capability to the native input tool.
Record the exact source, compiler, SDK, dependency lock and plugin hashes. Use
the external build commands from the [decoder recipe](devbench-136-arraydecode.md)
for the appropriate pinned source copy. The probe adds no install or launch step.

The `inventory_menu` tool accepts an optional `itemFormId`, an exact runtime
FormID such as `0x00064B2E`. Its schema-version-1 result is
copied in one SKSE UI task with a 1500 ms native deadline. It reads the pause
counter through `UI::GameIsPaused()` and finds the actual InventoryMenu object
on the UI stack. For an open InventoryMenu it reports the two native menu flag
values and reads the selected `ItemList` entry through CommonLib. The selected
entry's underlying `TESBoundObject` supplies the eight-digit runtime FormID.
Missing, updating and unresolved selections remain unavailable. A closed menu
has `selection.status: "closed"` and can coexist with a world paused by another
menu. The optional item read looks up the exact native form, uses the existing
player inventory with `GetInventoryCounts(filter, true)`, and reports its
quantity independently of selection. For alchemy forms it also reads
`AlchemyItem::IsFood()` and `IsPoison()`. The task exposes a monotonically
increasing sample ID and the live keyboard mapping for `Accept` in Menu Mode
when available. The stock Inventory movie uses this ordinary input to activate
the selected enabled entry. The effective Inventory movie controls how a key
changes focus or acts on a row. SkyUI and other replacements require their own
in-game activation and navigation evidence.

For the SkyUI candidate, pass `navigation: true` to read the category, ordered
filtered rows, first visible row and selected ordinal in the same sample. This
route requires SkyUI 6.11 SE in keyboard mode, focus on the items list, an open
and paused Inventory, no input-stack block and at most 64 item rows. When the
panel controls are ready, `inventory.navigationFocus` records the observed
keyboard focus group before and after the native read, with separate compound
and segmented results for logical and actual focus. When both records identify
the native item list, an unavailable path can be corroborated by the other
exact read. The `clik-keyboard` route applies when both logical reads identify
the native item list and both actual reads establish the group index is absent.
It requires the exact resolved Inventory movie and three SkyUI imports, native
movie focus, the registered input handler, the item-list display path and
inactive search. Unreadable or contradictory focus data blocks navigation.
Both routes require the selected movie row to agree with the actual selected
native FormID and verify the effect of each input. The executor can refresh a
transient initial focus or updating state with at most five read-only checks of
the same pinned movie, owned world and target item before input.

For list readiness, `inventory.navigationSettle` keeps the panel state,
both list flags and the observed timer fields. The pinned SkyUI build can
coalesce an update with an invalidate. The coalesced item route requires
known absent timer fields, a settled category list, exact assets, a matching
category and filter, and rebuilt rows and visible clip bindings corroborated
against the native item list. The response identifies this route with
`navigation.listSettle: "coalesced-item-update"`.
The executor waits for at most 24 fresh observations after one pulse. It
requires the actual adjacent category or row effect before continuing.

When a category changes, the executor requires selection to clear and
scroll to start at the first row, or to have no visible row in an empty
category. For an existing category that has scrolled, Down with no selection
uses the first visible row.

Set `inventory_movie` to `{"sha256":"<exact SWF SHA-256>"}` in the SE operator
configuration before qualification. The audited SkyUI 6.11 SE member in
`SkyUI_SE.bsa` has SHA-256
`9225ed93e1589e69f6d5305299e8e6847aaaea1323a3c39ba88360803c3d49a6`.
The optional `inventory_menu` parameter `assetIdentity:true` reads the fixed
`Interface/InventoryMenu.swf` through the owned game's Bethesda resource
stream. The response records the complete resource bytes' SHA-256 and, when
Inventory is open, the active Scaleform movie definition's logical URL in the
same UI task. This measures the currently resolved resource. Scaleform can
cache a movie. The receipt does not hash the cached movie bytes. The executor
checks the resource before test actions, then checks both observations through
the inventory actions and retains the original replies. An absent capability,
changed resource, unavailable URL or a different logical URL stops the action.

For archive qualification, Autotest checks the original native replies scoped
to the accepted scenario-step receipt and attempt. Each retained action sample
must match an original journal reply with the same cell, resource and sample
identity. Every sampled reply during navigation, equipment change or
consumption must show Inventory open and the UI pause active. Open and close
are transitions and can contain intermediate readings. The archive also binds
these observations to the initial playable cell for the canonical SE cycle.

The resulting `inventoryWindow` contains the sample and journal-line bounds.
A gap between sample IDs can include calls outside the action. The count of
original replies in the action stays distinct from that gap. The provider's
`worldPaused` reports the UI pause state at the same UI task as the sample.
The receipt records `continuousPauseProven: false` because the provider does
not observe all intervening state transitions or the exact input poll edge.
The generic `inventory_movie.verify_journal_samples` can consume original
replies from another archived case whose receipt and attempt have already
been verified.

Full-cycle `inventoryInputPulses` corroborates each original `tapUi` request,
its matching executor checkpoint, the exact before/after UI samples, and
neutral keyboard status before dispatch and after release. Repeated keys
must retain distinct native generations. A navigation that starts at the
requested selection can legitimately report zero pulses. This corroborates
the owned native input queue; the separate UI reads establish its effect.

`inventoryMenuEvents` reads original DevBench event envelopes bracketed by
the same owned process and world guards. It reconciles a leading producer
head only from subsequent contiguous sequences. A recorded close/reopen
invalidates an action that requires an open Inventory. An observed world
load or cell transition also invalidates the bracket. If the stream is
missing, gapped or does not contain the expected opening/closing event,
its corroboration is unavailable. An empty observed menu event list does
not establish that the native menu sink delivered all possible transitions.

The offline build and synthetic checks cover the candidate contract. Live
focus, category, keyboard and exact count behavior remain to be qualified with
the pinned SE profile and a generic provider build.

Both open and closed samples include the native input-stack gate, the player's
current cell FormID when available, and the live keyboard mappings for `Quick
Inventory` in Gameplay and `Cancel` in Menu Mode when available. These are
observations of the current engine bindings. Qualify the actual open and close
transitions with the effective Inventory movie, and verify that closing reaches
a readable gameplay world in the same cell.

`input` with `action: "tapUi"` uses the existing keyboard owner/lease and the
engine `BSInputEventQueue` through the input poll. It sends a single initial
press and its release on a bounded wall-clock timer without held-key repeats.
The ordinary `tap` retains the existing game-clock timing. A typed `tapUi`
receipt proves queued input and release. Subsequent UI and exact inventory
state establish the observed effect.

An equipment-aware build also advertises `equipment` as a boolean on
`inventory_menu`. Use `equipment:true` with `itemFormId` for an exact weapon
or armor form. In the same UI task, the filtered player inventory entry
provides the count and native `IsWorn()` result. The two hands use the actual
equipped engine objects and return a canonical FormID or null for each side.
The probe requires the existing player inventory and a loaded equipment
process. The read has no equip command.

For live SE qualification, record the owned gameplay state before opening
Inventory, open it through an ordinary input binding, and identify two different
known selected forms by navigating the real menu. Read each identity along with
the actual pause state and both menu flags. Repeat after closing Inventory and
while another pausing menu is open. Verify exact form identity against installed
items and verify that missing selection yields an unavailable result. Qualify
the ordinary activation on a disposable consumable, with live pause and
exact count decrement after the native key request and a no-consume mismatch
control. Preserve
owned-session restoration and the native probe's exact provider pins. A compiled
probe and offline protocol tests do not establish menu or form behavior in game.
