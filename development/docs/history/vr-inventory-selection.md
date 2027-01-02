> Historical reference. For current commands see the [native guide](../native-actions.md).

# Optional Skyrim VR Inventory selection observer

Build this separate SKSE plugin for Skyrim VR 1.4.15 against the public
DevBench ABI 001 and DevBench 1.44.0 or newer. It registers
`inspect kind=autotest_vr_inventory_selection`. The plugin reads the
native InventoryMenu on the SKSE UI queue and returns the current player cell,
menu state, world pause and selected runtime FormID when available.
The Scaleform-selected object must match the native list row. A closed,
updating or unreadable list has an explicit selection status.
FormID identifies the base form in the current list row. Count, distinct
stacks, input focus, menu navigation and equipment changes need their own
observations. Use `world.read` with `player.equipment` to observe the
equipped hand after a game action.

Use a fresh external Windows x64 build directory. Copy
`tools/native/vr_inventory_selection.xmake.lua` as `xmake.lua` and the
adjacent `.lock` as `xmake-requires.lock`. Copy `native/vr-inventory/*`
into `src`, `tests/native/InventorySelectionTest.cpp` into `tests`,
and `native/observation/DevBenchHost.h` plus the pinned DevBench API header,
source and both license texts into `sdk`. Set the
`AUTOTEST_INVENTORY_*` paths used by the recipe to the verified CommonLib,
OpenVR, DirectX, spdlog, SimpleIni, Xbyak, rapidcsv and JSON input trees and
library directories. Use headers and library built with the same CommonLib
configuration as the recipe. The reference inputs use [DevBench 1.44.0](owned-snapshot-example.md#acquire-the-sdk-and-build)
`6d8be08e`, CommonLibSSE-NG `abe9ca7` and OpenVR `60eb1878`.
The recipe's empty package lock allows a fully local build.

```powershell
xmake f -P . -p windows -a x64 -m releasedbg --toolchain=msvc --vs_toolset=14.51.36231 --vs_sdkver=10.0.26100.0
xmake build -P . AutotestVRInventorySelection
xmake build -P . AutotestVRInventorySelectionTests
xmake run -P . AutotestVRInventorySelectionTests
```

Stage the exact resulting DLL in the owned test profile and declare a
read-only `inspect_dependencies` entry. Fill in the two DLL hashes from
the actual provider files.

```json
{
  "inspect_dependencies": {
    "autotest_vr_inventory_selection": {
      "inputSchemaSha256": "840cb0f58caa3a7e2c7256a22e961f064f3f02c1e42b4f456c08e4c99747bc02",
      "modules": {
        "autotestvrinventoryselection.dll": "<observer sha256>",
        "devbench.dll": "<DevBench sha256>"
      },
      "probe": {
        "args": {},
        "equals": {
          "ok": true,
          "contract": "autotest.vr.inventory-selection/1",
          "phase": "skse_ui_task"
        }
      }
    }
  }
}
```

Use `{"tool":"inspect","args":{"kind":"autotest_vr_inventory_selection"}}`
in a scenario step. Read `inventory.selection.status` and require `selected` before using its
`formId` in a scenario. The task accepts one pending read and uses a
1.5-second deadline. Preparation and native build checks require a
separate live qualification of the stock VR UI and any replacement UI.

## One observed touch

In the owned virtual Vive file route, a scenario can try one explicit
trackpad touch with the Inventory open and paused:

```json
{"tool":"platform","args":{"operation":"controller.perform","request":{"action":"touch-vive-inventory","hand":"right","direction":"north","holdSeconds":0.25,"fromFormId":"0x0001397E","toFormId":"0x00012EB7"}}}
```

Use a finite step timeout that leaves time for the native reads and neutral
cleanup. The direction specifies a physical Y axis (`north` positive,
`south` negative). Keep the native observer configured and pinned. The
executor checks the current row twice, touches without clicking, confirms
its release, and then requires the exact new row. `inventorySelection`
contains the before and after samples. `controllerTouch`, `driver` and
`openVR` report what the input route observed.

A different, unchanged, stale or unavailable row rejects the action. A
world/cell change or an Inventory open/close event in the guarded bracket
also rejects it. The executor does not repeat input to chase the expected
row. A click is excluded because the loaded UI can map it to another
action such as dropping an item. Verify each game's actual UI and binding
before relying on a given touch to navigate. Sampled menu and pause data
do not establish continuous pause between samples.

## Equip one selected weapon

The 1.1 observer adds `equippedHands` and `viveEquip` to the same UI
sample. A known empty hand returns `null`. If the player process, a form
pointer, the VR handedness setting or the loaded logical Equip binding is
unavailable, its corresponding observation has an explicit unavailable
status. The input schema and selection fields stay compatible with 1.0.

For a virtual Vive profile with the control map and Inventory movie pinned
as positive VFS inputs, use the actual physical hand for the target slot:

```json
{"tool":"platform","args":{"operation":"controller.perform","request":{"action":"equip-vive-inventory","hand":"right","slot":"right","holdSeconds":0.25,"formId":"0x0001397E"}}}
```

The example assumes right-handed VR settings. The loaded Item Menu mappings
must identify an unmodified trigger for RightEquip on VivePrimary and
LeftEquip on ViveSecondary. The leading physical controller follows the
current game setting. Select a one-handed weapon that is absent from both
hands. After two matching source samples the step presses the chosen
trigger once, verifies release, then reads both slots in the same open
menu. It requires the target slot to hold the exact weapon and the other
slot to remain unchanged. `inventoryEquipment` preserves the native
before/after reads. Closing the menu and drawing the weapon are separate
actions. A delayed or unobserved effect fails the step without replay.

Version 1.2 also reads `viveReady` from the loaded Gameplay mapping.
It admits the stock unmodified primary Vive Application Menu button
for `Tween Or Ready Weapon`. A game-side outcome is still required.
[Ready weapon action](platform.md#ready-or-sheathe-an-equipped-vr-weapon)
