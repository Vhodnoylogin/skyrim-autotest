#pragma once
#include "WorldRuntime.h"
#include "IntroRecords.h"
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
    return stockRecords(Target==Edition::vr,provider(q),provider(selector()))?"vanilla":"unknown";
}
inline Sample inspect(RE::UI* ui) {
    auto* q=RE::TESForm::LookupByID<RE::TESQuest>(questId);
    auto* g=selector();
    auto* controls=RE::ControlMap::GetSingleton();
    if (!q || !g || !controls) return Sample::failed("introRecordsUnavailable");
    using Flag=RE::ControlMap::UEFlag;
#ifdef OBSERVER_SE104
    const auto flags=controls->GetRuntimeData().enabledControls;
#else
    // Skyrim VR 1.4.15 only. CommonLib's versioned runtime data starts at
    // 0x108 on VR, followed by two arrays. The pinned VR SDK exposes the
    // flat member at 0x118, inside the VR linked mappings instead.
    static_assert(offsetof(RE::ControlMap,enabledControls)==0x118);
    static_assert(sizeof(decltype(controls->enabledControls))==4);
    const auto flags=REL::RelocateMember<decltype(controls->enabledControls)>(controls,0x138);
#endif
    return {json{{"provider",detect()},{"quest",Hex(questId)},{"stage",q->GetCurrentStageID()},
        {"questProvider",provider(q)},{"selectorProvider",provider(g)},{"selector",g->value},
        {"armed",armed},{"completed",q->IsCompleted()},{"creator",ui->IsMenuOpen("RaceSex Menu")},
        {"movement",flags.all(Flag::kMovement)},{"looking",flags.all(Flag::kLooking)},
        {"activate",flags.all(Flag::kActivate)},{"fighting",flags.all(Flag::kFighting)}},nullptr};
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
