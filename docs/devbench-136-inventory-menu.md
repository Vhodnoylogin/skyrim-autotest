# Native Inventory observation for DevBench 1.36

The Autotest source includes a read-only Inventory probe for the exact
[DevBench 1.36 source and CommonLib checkout](devbench-136-arraydecode.md).
Copy the pinned source and its initialized submodules into a disposable
external build directory. The probe can also use a copy of the exact separately
prepared decoder repair. Keep the original checkout and installed plugin intact.

```powershell
python tools/apply_devbench_136_inventory_menu.py --source '<build>/source'
python tools/apply_devbench_136_inventory_menu.py --source '<build>/source' --apply
```

The first command reviews the pinned input and reports the staged hashes. The
second stages two owned source files and registers one read-only DevBench tool.
Record the exact source, compiler, SDK, dependency lock and plugin hashes. Use
the external build commands from the [decoder recipe](devbench-136-arraydecode.md)
for the appropriate pinned source copy. The probe adds no install or launch step.

The `inventory_menu` tool takes no arguments. Its schema-version-1 result is
copied in one SKSE UI task with a 1500 ms native deadline. It reads the pause
counter through `UI::GameIsPaused()` and finds the actual InventoryMenu object
on the UI stack. For an open InventoryMenu it reports the two native menu flag
values and reads the selected `ItemList` entry through CommonLib. The selected
entry's underlying `TESBoundObject` supplies the eight-digit runtime FormID.
Missing, updating and unresolved selections remain unavailable. A closed menu
has `selection.status: "closed"` and can coexist with a world paused by another
menu. This samples the UI engine's pause state once and issues no input.

For live SE qualification, record the owned gameplay state before opening
Inventory, open it through an ordinary input binding, and identify two different
known selected forms by navigating the real menu. Read each identity along with
the actual pause state and both menu flags. Repeat after closing Inventory and
while another pausing menu is open. Verify exact form identity against installed
items and verify that missing selection yields an unavailable result. Preserve
owned-session restoration and the native probe's exact provider pins. A compiled
probe and offline protocol tests do not establish menu or form behavior in game.
