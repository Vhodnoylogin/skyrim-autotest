#pragma once
// Public observer SDK, ABI 1. Header-only. Include the generated PluginConfig.h.
#include "PluginConfig.h"
#include "OwnedSnapshotProvider.h"
#include "SEDirectPump.h"
#include "VRInitialWorld.h"
#include "EngineRuntime.h"
#include "InstalledCore.h"

namespace autotest::plugin {
using observation::Json;
using Message = SKSE::MessagingInterface::Message;

// Valid for this call only. No game pointer may outlive the callback.
struct ActorView {
    RE::Actor& actor;
    RE::NiAVObject& root;
    RE::TESObjectCELL& cell;
    std::uint32_t handle;
    std::uint64_t epoch;
};

inline std::uint64_t MonotonicNs() noexcept
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        observation::Clock::now().time_since_epoch()).count();
}

// Resolve the engine's renderer counter on the game thread before calling any
// external producer. A callback frame is not a claim about a solver's substep.
inline std::atomic<const std::uint32_t*> renderCounter{};
inline std::uint32_t Frame() noexcept
{
    const auto* counter=renderCounter.load(std::memory_order_acquire);
    return counter ? *static_cast<const volatile std::uint32_t*>(counter) : 0;
}

template<class Observer>
struct Adapter : observation::VRInitialWorld {
    using NativeStartupWitness = void;
    static constexpr auto kind = config::provider;
    static constexpr auto version = config::version;
    static constexpr auto descriptor = config::descriptor;
    static constexpr auto RunPump = &observation::SEDirectPump::Run;
    static constexpr auto RunVRPump = &observation::VRDirectPump::Run;
    static constexpr auto AcceptsVRPumpCaller = &observation::VRDirectPump::AcceptsCaller;

    static std::uint32_t ParseTarget(const Json& field) requires(config::actor)
    {
        if (!field.is_number_unsigned()) return 0;
        const auto id=field.get<std::uint64_t>();
        return id<=UINT32_MAX ? static_cast<std::uint32_t>(id) : 0;
    }

    static void Describe(Json& out)
    {
        out["pluginApi"]=1;
        if constexpr (requires { Observer::Describe(out); }) Observer::Describe(out["domains"]);
    }

    template<class... Args>
    static const char* Read(Json& out, const Args&... args)
    {
        if (auto* graphics=RE::BSGraphics::State::GetSingleton())
            renderCounter.store(&graphics->GetFrameCount(),std::memory_order_release);
        const auto frame=Frame();
        // Never allow a plugin payload to replace the executor envelope.
        Json payload=Json::object();
        if (const auto* error=Observer::Read(payload,args...)) return error;
        if (!payload.is_object()) return "invalid_payload";
        for (auto& [key,value] : payload.items()) {
            if (out.contains(key) || key=="actor" || key=="sample" || key=="producerFrame" ||
                key=="frameSource" || key=="available" || key=="taskAuthority" || key=="initialWorld" ||
                key=="nativeStartupWitness" || key=="error") return "reserved_field";
            out[key]=std::move(value);
        }
        out["producerFrame"]=frame && frame==Frame() ? Json(frame) : Json(nullptr);
        out["frameSource"]="BSGraphics.State.frameCount";
        return nullptr;
    }

    static const char* Sample(Json& out) requires(!config::actor) { return Read(out); }

    static const char* Sample(Json& out, std::uint32_t target) requires(config::actor && !config::selectable)
    {
        return ActorSample(out,target,nullptr);
    }

    static const char* SampleSelected(Json& out, std::uint32_t target, const Json& selection)
        requires(config::selectable)
    {
        return ActorSample(out,target,selection);
    }

    static const char* ActorSample(Json& out, std::uint32_t target, const Json& selection)
    {
        auto* actor=RE::TESForm::LookupByID<RE::Actor>(target);
        if (!actor || actor->IsDeleted() || actor->IsDisabled()) return "actor_unavailable";
        auto* cell=actor->GetParentCell();
        auto* root=actor->loadedData ? actor->loadedData->data3D.get() : nullptr;
        if (!root) root=actor->Get3D(false);
        if (!root || !cell || !cell->IsAttached()) return "third_person_world_unavailable";
        const auto handle=actor->GetHandle().native_handle();
        if (!handle) return "actor_handle_unavailable";
        const ActorView view{*actor,*root,*cell,handle,out.at("lifecycleEpoch").get<std::uint64_t>()};
        if constexpr (config::selectable) {
            if (const auto* error=Read(out,view,selection)) return error;
        } else if (const auto* error=Read(out,view)) return error;
        out["actor"]={{"form",target},{"runtimeHandle",handle},{"cell",cell->GetFormID()}};
        if (!actor->IsDynamicForm()) {
            if (const auto* file=actor->GetFile(0))
                out["actor"].update({{"plugin",file->fileName},{"localId",actor->GetLocalFormID()}});
        }
        return nullptr;
    }

    static void OnTransition(std::uint64_t epoch, bool loaded, std::uint32_t event)
    {
        if constexpr (requires { Observer::Reset(); }) Observer::Reset();
    }
};

template<class Observer>
struct Host {
    static inline observation::Provider<Adapter<Observer>> provider;
    static void MessageReceived(Message* msg)
    {
        if (!msg) return;
        provider.OnMessage(msg);
        if constexpr (requires { Observer::OnMessage(*msg); }) Observer::OnMessage(*msg);
    }
    static bool Load(const SKSE::LoadInterface* load)
    {
        if (config::se && autotest::observation::UnanchoredFlat(load)) return true;
        const auto anchors=observation::AnchoredRuntime(load);
        if (!(anchors.se && config::se) && !(anchors.vr && config::vr)) return false;
        if constexpr (config::requiresCore) {
            // Successful, inert load avoids blocking SKSE with an installation dialog.
            if (!EnabledForGame(anchors.vr)) return true;
        }
        if (!provider.Initialize(load,anchors.se,anchors.vr)) return false;
        const auto* messaging=SKSE::GetMessagingInterface();
        return messaging && messaging->RegisterListener(MessageReceived);
    }
};
}

#define AUTOTEST_PLUGIN(Observer) \
    SKSEPluginInfo( \
        .Version = AUTOTEST_PLUGIN_VERSION, \
        .Name = autotest::plugin::config::name, \
        .Author = autotest::plugin::config::author, \
        .StructCompatibility = SKSE::StructCompatibility::Independent, \
        .RuntimeCompatibility = SKSE::VersionIndependence::AddressLibrary \
    ) \
    SKSEPluginLoad(const SKSE::LoadInterface* load) { return autotest::plugin::Host<Observer>::Load(load); }
