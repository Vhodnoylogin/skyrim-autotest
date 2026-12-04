#pragma once

#include <RE/Skyrim.h>

#include <cstdint>
#include <string_view>

namespace autotest::observation {

// A cold read-only witness, matching the native World Observer's startup boundary.
struct VRInitialWorld {
    static std::uint32_t ObserveVRInitialCell()
    {
        auto* ui = RE::UI::GetSingleton();
        auto* player = RE::PlayerCharacter::GetSingleton();
        auto* cell = player ? player->GetParentCell() : nullptr;
        if (!ui || !cell || player->GetFormID() != 0x14 || !player->Is3DLoaded() ||
            !player->Get3D() || !cell->IsAttached() || ui->GameIsPaused()) {
            return 0;
        }
        const auto* editorId = cell->GetFormEditorID();
        const std::string_view editor = editorId ? editorId : "";
        if (editor.empty() || editor == "VRPlayroom01" || editor == "VRPlayroom") {
            return 0;
        }
        for (const auto* name : {"Main Menu", "Loading Menu", "RaceSex Menu", "CalibrationOptionMenu",
                                 "MessageBoxMenu", "Fader Menu", "Console"}) {
            if (ui->IsMenuOpen(name)) {
                return 0;
            }
        }
        return cell->GetFormID();
    }
};

}
