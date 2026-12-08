# Optional Skyrim VR Inventory selection observer

Build this separate SKSE plugin for Skyrim VR 1.4.15 against the public
DevBench ABI 001 and DevBench 1.39 or newer. It registers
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
and the public DevBench API header and source into `sdk`. Set the
`AUTOTEST_INVENTORY_*` paths used by the recipe to the verified CommonLib,
OpenVR, DirectX, spdlog, SimpleIni, Xbyak, rapidcsv and JSON input trees and
library directories. Use headers and library built with the same CommonLib
configuration as the recipe. The reference inputs use DevBench 1.39.0 source
`294f40e5`, CommonLibSSE-NG `abe9ca7` and OpenVR `60eb1878`.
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
