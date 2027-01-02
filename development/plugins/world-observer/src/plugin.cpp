#include "WorldRuntime.h"
#include "Physics.h"
#include "Scene3D.h"
#include <cstring>

namespace observer::world {
const char* const Version = "0.10.0";

void Prepare(std::uint32_t) {}

void WorldChanged(std::uint32_t message, bool initial) {
    if (initial || message != SKSE::MessagingInterface::kPostLoadGame)
        observer::physics::Invalidate();
}

InitialScene StartScene(RE::PlayerCharacter* player, RE::TESObjectCELL* cell) {
    const auto editor = cell->GetFormEditorID();
    return {observer::SceneRoot(player) != nullptr, !editor || std::strcmp(editor, "VRPlayroom01") == 0};
}

json Capabilities() {
    return {{"schemaVersion",1},{"ok",true},{"observerVersion",Version},{"sessionId",session},
        {"readOnly",true},{"phase","skse_main_thread_task"},
        {"domains",{{"references",true},{"nodes",true},{"actorState",true},{"vrPicking",true},{"physics",true},{"render",false}}},
        {"bounds",{{"refs",16},{"nodes",64},{"requestBytes",16384},{"pendingTasks",4},{"timeoutMs",{100,3000}}}},
        {"physics",{{"bodies",true},{"contactCallbacks",true},{"boundedCapture",true},{"maximumCaptureMs",60000},{"currentManifold",false},{"continuousContactCoverage",false},
                    {"bounds",{{"refs",16},{"bodies",64},{"sceneNodes",2048},{"contactRing",256},{"worldLifetimeSubscriptions",32},{"leaseMs",5000}}}}},
        {"renderReason","No renderer provider"}};
}

json ReadVRPicking(std::uint64_t gen) {
    json out{{"status","available"},{"phase","skse_main_thread_task"},
        {"units","skyrim_engine_units"},{"space","world"},
        {"collisionPointValidity","raw engine field; not proof of a fresh hit"},
        {"devices",json::object()},{"nodes",json::object()}};
    const auto picks = RE::CrosshairPickData::GetSingleton();
    if (!picks) return {{"status","unavailable"},{"reason","VR pick data unavailable"}};
    // SkyrimVR1.4.15 holds three target handles from offset4 and three
    // collision points from offset0x28. The pinned3.7.0 flat SDK declaration
    // represents one device, so do not dereference its named scalar fields.
    std::array<std::uint32_t,3> handles{};
    std::array<RE::NiPoint3,3> points{};
    static_assert(sizeof(RE::NiPoint3)==12);
    const auto bytes = reinterpret_cast<const std::byte*>(picks);
    std::memcpy(handles.data(),bytes+4,sizeof(handles));
    std::memcpy(points.data(),bytes+0x28,sizeof(points));
    std::array<std::uint32_t,3> rechecked{};
    std::memcpy(rechecked.data(),bytes+4,sizeof(rechecked));
    if (handles!=rechecked) return {{"status","unavailable"},{"reason","VR target handles changed during read"}};
    constexpr std::array names{"left","right","headset"};
    for (std::size_t i=0;i<3;++i) {
        RE::NiPointer<RE::TESObjectREFR> ref;
        if (handles[i]) RE::LookupReferenceByHandle(handles[i],ref);
        json device{{"targetStatus",handles[i] ? (ref ? "available" : "unavailable") : "none"},
                    {"target",ref ? Identity(ref.get(),gen) : json(nullptr)},
                    {"collisionPoint",Vec(points[i])}};
        if (!observer::Finite(device)) device={{"targetStatus","unavailable"},{"reason","Non-finite VR picking data"}};
        out["devices"][names[i]]=std::move(device);
    }
    const auto player = RE::PlayerCharacter::GetSingleton();
    const auto nodes = player ? player->GetVRNodeData() : nullptr;
    if (nodes) {
        const auto add = [&](const char* role, RE::NiNode* node) {
            json value = node ? json{{"status","available"},{"world",Transform(node->world)},
                                     {"name",node->name.c_str() ? node->name.c_str() : ""}}
                              : json{{"status","unavailable"},{"reason","VR node missing"}};
            if (!observer::Finite(value)) value={{"status","unavailable"},{"reason","Non-finite VR node transform"}};
            out["nodes"][role]=std::move(value);
        };
        add("leftWand",nodes->LeftWandNode.get());
        add("rightWand",nodes->RightWandNode.get());
        add("uprightHmd",nodes->UprightHmdNode.get());
        add("primaryAim",nodes->PrimaryMagicAimNode.get());
        add("secondaryAim",nodes->SecondaryMagicAimNode.get());
    }
    // Exact VR layout: first context at0x60, BSTArray stride0x18; device3/4
    // are Vive primary/secondary. The older SDK enum names these differently.
    json bindings{{"status","unavailable"},{"reason","Gameplay control map unavailable"}};
    const auto controlMap = RE::ControlMap::GetSingleton();
    const auto context = controlMap ? controlMap->controlMap[0] : nullptr;
    if (context) {
        bindings={{"status","available"},{"context","gameplay"},{"devices",json::object()}};
        static_assert(sizeof(RE::BSTArray<RE::ControlMap::UserEventMapping>)==0x18);
        constexpr std::array deviceNames{"vivePrimary","viveSecondary"};
        constexpr std::array events{"Activate","Teleport Or Activate","Jump","Sneak Or Jump"};
        for (std::size_t role=0;role<2;++role) {
            const auto& mappings=context->deviceMappings[3+role];
            if (mappings.size()>256) {
                bindings={{"status","unavailable"},{"reason","Gameplay mapping bound exceeded"}}; break;
            }
            auto values=json::object();
            for (const char* event:events) {
                auto matches=json::array();
                for (const auto& mapping:mappings) {
                    if (mapping.eventID==event) matches.push_back({{"key",mapping.inputKey},
                        {"modifier",mapping.modifier},{"linked",mapping.linked}});
                }
                values[event]=std::move(matches);
            }
            bindings["devices"][deviceNames[role]]=std::move(values);
        }
    }
    out["gameplayBindings"]=std::move(bindings);
    return out;
}
RE::NiAVObject* ReadRoot(RE::TESObjectREFR* ref, bool first, std::uint64_t, json&) {
    return observer::SceneRoot(ref, first);
}

void ReadActorFields(RE::TESObjectREFR* ref, const Query& request, json& out) {
    if (request.actorState) {
        auto actor=ref->As<RE::Actor>();
        if(!actor)out["actorState"]={{"status","unavailable"},{"reason","Reference is not an actor"}};
        else {
            const auto state=actor->AsActorState();json worn=json::array();
            // noInit avoids creating inventory changes while observing equipment.
            const auto inventory=actor->GetInventory([](RE::TESBoundObject&){return true;},true);
            if(inventory.size()>256)out["actorState"]={{"status","unavailable"},{"reason","Actor inventory exceeds256entries"}};
            else {
                for(const auto& [object,entry]:inventory)if(object && entry.second && entry.second->IsWorn())worn.push_back(Hex(object->GetFormID()));
                const auto left=actor->GetEquippedObject(true),right=actor->GetEquippedObject(false);
                static_assert(offsetof(RE::TESObjectREFR::REFERENCE_RUNTIME_DATA,refScale)==8);
                const auto referenceScale=ref->GetReferenceRuntimeData().refScale;
                out["actorState"]={{"status","available"},{"referenceScalePercent",referenceScale},
                    {"referenceScale",referenceScale/100.0},{"effectiveScale",out["scale"]},
                    {"scaleBasis","reference runtime refScale percent separate from engine GetScale including actor height"},
                    {"lifeState",static_cast<unsigned>(state->GetLifeState())},
                    {"restrained",state->GetLifeState()==RE::ACTOR_LIFE_STATE::kRestrained},
                    {"knockState",static_cast<unsigned>(state->GetKnockState())},{"wornForms",worn},
                    {"equippedLeft",left?json(Hex(left->GetFormID())):json(nullptr)},
                    {"equippedRight",right?json(Hex(right->GetFormID())):json(nullptr)}};
            }
        }
    }
}

json Frame() {
    try {
        static REL::Relocation<std::int32_t*> counter{REL::RelocationID(525008,411489)};
        return *counter;
    } catch (...) { return nullptr; }
}

bool ReadDomains(const Query& request, std::uint64_t gen, std::int64_t, json& out) {
    out["vrPicking"] = ReadVRPicking(gen);
    bool complete = true;
    if (!request.physicsRefs.empty()) {
        out["physics"]=observer::physics::Snapshot(request,gen,generation,loading);
        complete &= out["physics"]["status"]=="available";
        out["coherence"]["physics"]="separate_world_lock_and_asynchronous_contact_callbacks";
    }
    return complete;
}
}

namespace {
bool Supported(const REL::Version& version) {
    // SKSEVR reports 1.4.15.1, whereas the executable reports 1.4.15.0.
    return version[0] == 1 && version[1] == 4 && version[2] == 15 && version[3] <= 1;
}
}

extern "C" __declspec(dllexport) bool SKSEAPI SKSEPlugin_Query(const SKSE::QueryInterface* skse, SKSE::PluginInfo* info) {
    if (!skse || !info) return false;
    info->infoVersion = SKSE::PluginInfo::kVersion;
    info->name = "SkyrimWorldObserver";
    info->version = 0x000A0000;
    return !skse->IsEditor() && Supported(skse->RuntimeVersion());
}
extern "C" __declspec(dllexport) bool SKSEAPI SKSEPlugin_Load(const SKSE::LoadInterface* skse) {
    if (!skse || skse->IsEditor() || !Supported(skse->RuntimeVersion())) return false;
    return observer::world::Load(skse);
}
