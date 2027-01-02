#pragma once
#include "WorldRuntime.h"
#include "autotest/Game.h"

namespace observer::world::intro {
using namespace autotest;
// MQ101's stock stage 0 item 3 moves to the Helgen exit and opens the editor.
// This is a process-local selector. Never change a profile or a plugin file.
inline constexpr std::uint32_t questId=0x3372B, selectorId=0x4679E;
inline bool armed=false; // game thread only
inline std::string provider(RE::TESForm* form) {
    auto* file=form ? form->GetFile() : nullptr;
    return file?std::string(file->GetFilename()):"";
}
inline RE::TESGlobal* selector() {
    return RE::TESForm::LookupByID<RE::TESGlobal>(selectorId);
}
inline std::string detect() {
    auto* data=RE::TESDataHandler::GetSingleton();
    if (!data) return "unknown";
    for (const auto* name:{"Realm of Lorkhan - Custom Alternate Start - Choose your own adventure.esp",
            "Alternate Start - Live Another Life.esp","Skyrim Unbound.esp","AlternatePerspective.esp"})
        if (data->LookupLoadedModByName(name)) return name;
    auto* q=RE::TESForm::LookupByID<RE::TESQuest>(questId);
    const auto stock=[](const std::string& name) {
        return _stricmp(name.c_str(),"Skyrim.esm")==0 || _stricmp(name.c_str(),"Update.esm")==0;
    };
    return stock(provider(q)) && stock(provider(selector()))?"vanilla":"unknown";
}
inline Sample inspect(RE::UI* ui) {
    auto* q=RE::TESForm::LookupByID<RE::TESQuest>(questId);
    auto* g=selector();
    auto* controls=RE::ControlMap::GetSingleton();
    if (!q || !g || !controls) return Sample::failed("introRecordsUnavailable");
    return {json{{"provider",detect()},{"quest",Hex(questId)},{"stage",q->GetCurrentStageID()},
        {"questProvider",provider(q)},{"selectorProvider",provider(g)},{"selector",g->value},
        {"armed",armed},{"completed",q->IsCompleted()},{"creator",ui->IsMenuOpen("RaceSex Menu")},
        {"movement",controls->IsMovementControlsEnabled()},{"looking",controls->IsLookingControlsEnabled()},
        {"activate",controls->IsActivateControlsEnabled()},{"fighting",controls->IsFightingControlsEnabled()}},nullptr};
}
inline bool arm() {
    auto* g=selector();
    if (armed || !g || generation.load()!=0 || detect()!="vanilla" || g->value!=0.0f) return false;
    g->value=3.0f;
    armed=true;
    return true;
}
inline Sample restore() {
    auto* g=selector();
    if (!armed || !g || detect()!="vanilla" || (g->value!=3.0f && g->value!=0.0f))
        return Sample::failed("introSelectorNotOwned");
    const bool changed=g->value!=0.0f;
    g->value=0.0f;
    armed=false;
    return {json{{"restored",g->value==0.0f},{"changed",changed}},nullptr};
}
}
