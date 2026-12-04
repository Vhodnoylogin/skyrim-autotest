// A separate SKSE consumer of the public DevBench extension interface.
#include "../observation/OwnedSnapshotProvider.h"
#include "../observation/SEDirectPump.h"
#include "../observation/VRInitialWorld.h"

#include <cmath>

SKSEPluginInfo(
    .Version = {1, 0, 0, 0},
    .Name = "AutotestExampleObserver",
    .Author = "Skyrim Autotest",
    // The sampled TESForm/TESObjectREFR fields precede the versioned 1.6.629 layout.
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = SKSE::VersionIndependence::AddressLibrary
)

namespace {
using autotest::observation::Json;

struct ExamplePlayer : autotest::observation::VRInitialWorld {
    static constexpr auto kind = "autotest_example_player";
    static constexpr auto version = "1.0.0";
    static constexpr auto RunPump = &autotest::observation::SEDirectPump::Run;
    static constexpr auto RunVRPump = &autotest::observation::VRDirectPump::Run;
    static constexpr auto AcceptsVRPumpCaller = &autotest::observation::VRDirectPump::AcceptsCaller;
    static constexpr auto descriptor = R"json({
        "description": "Read the player reference and position on the verified game thread.",
        "readOnly": true,
        "inputSchema": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "action"],
            "properties": {
                "kind": {"const": "autotest_example_player"},
                "action": {"enum": ["snapshot", "capabilities"]},
                "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
                "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
            }
        }
    })json";

    static void Describe(Json&) {}

    static const char* Sample(Json& reply)
    {
        const auto* player = RE::PlayerCharacter::GetSingleton();
        if (!player || player->GetFormID() != 0x14 || !player->GetParentCell()) {
            return "player_reference_unavailable";
        }
        const auto position = player->GetPosition();
        if (!std::isfinite(position.x) || !std::isfinite(position.y) || !std::isfinite(position.z)) {
            return "player_position_nonfinite";
        }
        reply["units"] = "skyrim_engine_units";
        reply["player"] = {
            {"formId", "0x00000014"}, {"loaded3D", player->Is3DLoaded()},
            {"position", Json::array({position.x, position.y, position.z})}
        };
        return nullptr;
    }
};

bool ExactSEThreadRuntime(REL::Version loader, bool editor, bool vr, REL::Version executable) noexcept
{
    return !editor && !vr && loader == SKSE::RUNTIME_SSE_1_7_104 && executable == SKSE::RUNTIME_SSE_1_7_104;
}

autotest::observation::Provider<ExamplePlayer> provider;

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    provider.OnMessage(message);
}
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    if (!load) {
        return false;
    }
    const auto loader = load->RuntimeVersion();
    const bool anchorSE = loader == SKSE::RUNTIME_SSE_1_7_104 && !load->IsEditor() &&
        ExactSEThreadRuntime(loader, false, REL::Module::IsVR(), REL::Module::get().version());
    constexpr std::uint32_t packedSKSEVR2012 = (2u << 24) | (12u << 4);
    const bool anchorVR = loader == REL::Version{1, 4, 15, 1} && !load->IsEditor() &&
        load->SKSEVersion() == packedSKSEVR2012 && REL::Module::IsVR() &&
        REL::Module::get().version() == SKSE::RUNTIME_VR_1_4_15;
    if (!provider.Initialize(load, anchorSE, anchorVR)) {
        return false;
    }
    const auto* messaging = SKSE::GetMessagingInterface();
    return messaging && messaging->RegisterListener(OnMessage);
}
