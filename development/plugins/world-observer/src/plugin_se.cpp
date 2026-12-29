#include "WorldRuntime.h"
#include "RootObservation.h"
#include "SkeeObservation.h"
#include "OBodyObservation.h"

namespace observer::world {
const char* const Version = "0.3.1-se104-candidate";
static observer::RootObservation roots;

void Prepare(std::uint32_t message) {
    observer::skee::NegotiateProvider();
    if (message == SKSE::MessagingInterface::kPostPostLoad) observer::obody::Initialize();
}

void WorldChanged(std::uint32_t message, bool initial) {
    observer::obody::WorldChanged(generation.load(), loading.load(),
        initial ? "initialWorldObserved" : std::to_string(message));
}

InitialScene StartScene(RE::PlayerCharacter* player, RE::TESObjectCELL*) {
    return {player->Get3D(false) != nullptr, false};
}

json Capabilities() {
    return {{"schemaVersion",1},{"ok",true},{"observerVersion",Version},{"sessionId",session},
        {"readOnly",true},{"phase","skse_main_thread_task"},{"runtime","SkyrimSE1.7.104.0"},
        {"domains",{{"references",true},{"nodes",true},{"actors",true},{"skee",true},{"obody",true},
                    {"actorState",false},{"vrPicking",false},{"physics",false},{"cbpc",false},{"render",false}}},
        {"skee",observer::skee::ProviderStatus()},{"obody",observer::obody::Capabilities()},
        {"nativeQualification","new actor/root/SKEE/OBody domains require separate game qualification"},
        {"bounds",{{"refs",16},{"nodes",64},{"requestBytes",16384},{"pendingTasks",4},{"timeoutMs",{100,3000}}}},
        {"producerFrameAvailable",false},{"producerFrameReason","No frame relocation qualified for this SE subset"},
        {"physicsReason","SE subset contains no physics collector"},{"renderReason","No renderer provider"}};
}

json RootIdentity(RE::TESObjectREFR* ref, RE::NiAVObject* root, bool firstPerson, std::uint64_t gen) {
    const auto token = roots.Observe(gen, ref->GetFormID(), ref->GetHandle().native_handle(),
        firstPerson, reinterpret_cast<std::uintptr_t>(root));
    return {{"sampledRootToken",root ? json(token) : json(nullptr)}, {"firstPerson",firstPerson},
        {"identityBasis","sampled_pointer_and_handle_changes_no_object_retention"},
        {"unobservedAddressReuseDetectable",false}, {"loadedResourcePathsAvailable",false}};
}
json ReadActor(RE::TESObjectREFR* ref) {
    const auto actor = ref->As<RE::Actor>();
    if (!actor) return {{"status","unavailable"},{"reason","Reference is not an actor"}};
    const auto base = actor->GetActorBase();
    if (!base) return {{"status","unavailable"},{"reason","Actor base is unavailable"}};
    const float raw = base->weight;
    const bool valid = std::isfinite(raw) && raw >= 0 && raw <= 100;
    const auto race = actor->GetRace();
    const auto baseRace = base->GetRace();
    return {{"status",valid && race && baseRace ? "available" : "unavailable"}, {"baseForm",Hex(base->GetFormID())},
        {"raceStatus",race && baseRace ? "available" : "unavailable"},
        {"sex",static_cast<int>(base->GetSex())}, {"race",race ? json(Hex(race->GetFormID())) : json(nullptr)},
        {"baseRace",baseRace ? json(Hex(baseRace->GetFormID())) : json(nullptr)},
        {"weight",{{"status",valid ? "available" : "unavailable"},
            {"rawNPCWeight",std::isfinite(raw) ? json(raw) : json(nullptr)},
            {"normalizedNPCWeight",valid ? json(double(raw)/100.0) : json(nullptr)},
            {"basis","TESNPC::weight; normalized is raw/100"},
            {"renderedMeshInterpolationVerified",false}}}};
}
RE::NiAVObject* ReadRoot(RE::TESObjectREFR* ref, bool first, std::uint64_t gen, json& out) {
    auto* root = ref->Get3D(first);
    out["rootIdentity"] = RootIdentity(ref, root, first, gen);
    return root;
}

void ReadActorFields(RE::TESObjectREFR* ref, const Query& request, json& out) {
    if (request.actors) out["actor"] = ReadActor(ref);
}

json Frame() { return nullptr; }

bool ReadDomains(const Query& request, std::uint64_t gen, std::int64_t deadline, json& out) {
    out["vrPicking"] = {{"status","unavailable"},{"reason","Flat game target"}};
    bool complete = true;
    if (!request.skeeRefs.empty()) {
        out["skee"] = json::array();
        for (const auto id : request.skeeRefs) {
            const auto ref = Ref(id);
            const auto actor = ref && !ref->IsDeleted() ? ref->As<RE::Actor>() : nullptr;
            auto value = observer::skee::Observe(actor, request.morphs,
                [gen,deadline] { return generation.load()==gen && !loading.load() && Now()<deadline; });
            value["form"] = Hex(id);
            if (ref) { value["identity"] = Identity(ref,gen); value["rootIdentity"] = RootIdentity(ref,ref->Get3D(false),false,gen); }
            if (value.value("status",std::string("unavailable")) != "available") complete = false;
            out["skee"].push_back(std::move(value));
        }
    }
    if (!request.obody.is_null()) {
        out["obody"] = observer::obody::Snapshot(request.obody,
            [gen,deadline] { return generation.load()==gen && !loading.load() && Now()<deadline; });
        if (out["obody"].value("status",std::string("unavailable")) != "available" ||
            out["obody"].value("quality",std::string("partial")) != "complete") complete = false;
    }
    if (request.cbpc) {
        out["cbpc"] = {{"status","unavailable"},{"reason","CBPC has no qualified provider-owned inventory/contact ABI"},
            {"inventoryAvailable",false},{"contactAvailable",false},{"negativeContactCoverageAvailable",false}};
        complete = false;
    }
    return complete;
}
}

extern "C" __declspec(dllexport) constinit SKSE::PluginVersionData SKSEPlugin_Version = [] {
    SKSE::PluginVersionData value{};
    value.PluginVersion({0,3,1,0});
    value.PluginName("SkyrimWorldObserver");
    value.AuthorName("Vhodnoylogin");
    value.UsesAddressLibrary();
    value.UsesUpdatedStructs();
    value.MinimumRequiredXSEVersion({2,3,1,0});
    value.CompatibleVersions({SKSE::RUNTIME_SSE_1_7_104});
    return value;
}();
extern "C" __declspec(dllexport) bool SKSEPlugin_Query(const SKSE::QueryInterface* skse,SKSE::PluginInfo* info) {
    if (!skse || !info) return false;
    info->infoVersion=SKSE::PluginInfo::kVersion; info->name="SkyrimWorldObserver"; info->version=0x00030100;
    return !skse->IsEditor() && skse->RuntimeVersion()==SKSE::RUNTIME_SSE_1_7_104;
}
extern "C" __declspec(dllexport) bool SKSEPlugin_Load(const SKSE::LoadInterface* skse) {
    if (!skse || skse->IsEditor() || skse->RuntimeVersion()!=SKSE::RUNTIME_SSE_1_7_104) return false;
    return observer::world::Load(skse);
}
