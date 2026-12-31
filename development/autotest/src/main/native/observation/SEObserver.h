#pragma once

#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

namespace autotest::observation::se {
inline constexpr auto Runtime = SKSE::RUNTIME_SSE_1_7_104;

inline bool Supports(const SKSE::QueryInterface* skse)
{
    return skse && !skse->IsEditor() && skse->RuntimeVersion().major() == 1 && skse->RuntimeVersion().minor() >= 5;
}

inline bool Query(const SKSE::QueryInterface* skse, SKSE::PluginInfo* info, const SKSE::PluginDeclaration& version)
{
    if (!Supports(skse) || !info) {
        return false;
    }
    info->infoVersion = SKSE::PluginInfo::kVersion;
    info->name = version.GetName().data();
    info->version = version.GetVersion().pack();
    return true;
}

template <class Initialize>
bool Load(const SKSE::LoadInterface* load, void (*listener)(SKSE::MessagingInterface::Message*), Initialize initialize)
{
    if (!Supports(load)) return false;
    // Direct pump and existing-handle offsets are specific to this image.
    // On other flat runtimes do not register the optional tool or touch its hooks.
    if (load->RuntimeVersion() != Runtime) return true;
    if (REL::Module::IsVR() || REL::Module::get().version() != Runtime || !initialize(load)) {
        return false;
    }
    const auto* messaging = SKSE::GetMessagingInterface();
    return messaging && messaging->RegisterListener(listener);
}

inline bool BlockingMenu(RE::UI& ui)
{
    return ui.IsModalMenuOpen() || ui.IsItemMenuOpen() || ui.IsApplicationMenuOpen() ||
           ui.IsMenuOpen(RE::MainMenu::MENU_NAME) || ui.IsMenuOpen(RE::LoadingMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::RaceSexMenu::MENU_NAME) || ui.IsMenuOpen(RE::MessageBoxMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::FaderMenu::MENU_NAME) || ui.IsMenuOpen(RE::DialogueMenu::MENU_NAME);
}
}  // namespace autotest::observation::se
