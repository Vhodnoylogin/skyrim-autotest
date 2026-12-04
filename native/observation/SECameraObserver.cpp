// Read-only active first-person camera snapshot for Skyrim SE 1.7.104.0.
#include "OwnedSnapshotProvider.h"
#include "SECameraBasis.h"
#include "SEDirectPump.h"
#include "SEExistingHandle.h"

#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

#include <cstdint>
#include <format>

namespace {
using autotest::observation::Json;
using autotest::observation::se_camera::BlockingMenu;
using autotest::observation::se_camera::CameraBasis;
using autotest::observation::se_camera::Point;
using autotest::observation::se_camera::PrimaryCamera;

constexpr auto supportedRuntime = SKSE::RUNTIME_SSE_1_7_104;
constexpr std::uint32_t playerForm = 0x00000014;
constexpr std::uint32_t playerBase = 0x00000007;

bool SupportsRuntime(const SKSE::QueryInterface* skse)
{
    return skse && !skse->IsEditor() && skse->RuntimeVersion() == supportedRuntime;
}

std::string Form(std::uint32_t value)
{
    return std::format("0x{:08X}", value);
}

struct CameraPolicy {
    static constexpr auto kind = "autotest_se_camera";
    static constexpr auto version = "1.0.0";
    static constexpr auto RunPump = &autotest::observation::SEDirectPump::Run;
    static constexpr auto descriptor = R"json({
        "description": "Read the active first-person SE camera and exact player in one main-thread sample.",
        "readOnly": true,
        "inputSchema": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "action"],
            "properties": {
                "kind": {"const": "autotest_se_camera"},
                "action": {"enum": ["snapshot", "capabilities"]},
                "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
                "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
            }
        }
    })json";

    static void Describe(Json& reply)
    {
        reply["protocol"] = "se-gameplay-camera/1";
        reply["edition"] = "se";
        reply["runtimeVersion"] = "1.7.104.0";
        reply["units"] = "skyrim_engine_units";
    }

    static const char* Sample(Json& reply)
    {
        auto* player = RE::PlayerCharacter::GetSingleton();
        auto* camera = RE::PlayerCamera::GetSingleton();
        auto* ui = RE::UI::GetSingleton();
        const auto* main = RE::Main::GetSingleton();
        const auto* controls = RE::ControlMap::GetSingleton();
        const auto* playerControls = RE::PlayerControls::GetSingleton();
        if (!player || !camera || !camera->cameraRoot || !camera->currentState || !ui || !main || !controls ||
            !playerControls || playerControls->blockPlayerInput ||
            !camera->IsInFirstPerson() || camera->currentState->id != RE::CameraState::kFirstPerson ||
            camera->IsInFreeCameraMode() || camera->cameraTarget.get().get() != player ||
            ui->GameIsPaused() || BlockingMenu(*ui) || ui->IsMenuOpen(RE::Console::MENU_NAME) ||
            main->GetRuntimeData().freezeTime || !controls->IsLookingControlsEnabled()) {
            return "first_person_gameplay_camera_unavailable";
        }
        if (player->GetFormID() != playerForm || player->IsDeleted() || player->IsDisabled() || !player->Get3D(false)) {
            return "loaded_player_unavailable";
        }
        const auto* base = player->GetActorBase();
        const auto handle = autotest::observation::ReadExistingSEHandle(*player);
        const auto* cell = player->GetParentCell();
        const auto position = Point(player->GetPosition());
        if (!base || base->GetFormID() != playerBase || !handle || !cell ||
            !cell->IsAttached() || !cell->GetFormID() || !autotest::look::Finite(position)) {
            return "exact_player_cell_unavailable";
        }

        auto* root = camera->cameraRoot.get();
        const auto* state = camera->currentState.get();
        auto* active = PrimaryCamera(*root);
        if (!active) {
            return "unique_camera_node_unavailable";
        }
        const auto origin = Point(active->world.translate);
        const auto basis = CameraBasis(*active, origin);
        if (!basis) {
            return "camera_projection_basis_unverified";
        }
        if (camera->cameraRoot.get() != root || camera->currentState.get() != state ||
            player->GetParentCell() != cell) {
            return "gameplay_camera_context_changed";
        }

        reply["player"] = {{"formId", Form(playerForm)}, {"baseFormId", Form(playerBase)},
                           {"runtimeHandle", handle}, {"cellFormId", Form(cell->GetFormID())}, {"position", position}};
        reply["camera"] = {{"pov", "first"}, {"stateId", static_cast<std::uint32_t>(state->id)},
                           {"origin", origin}, {"forward", basis->forward}, {"right", basis->right}, {"up", basis->up}};
        return nullptr;
    }
};

autotest::observation::Provider<CameraPolicy> provider;

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    provider.OnMessage(message);
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestSECameraObserver",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Dependent,
    .RuntimeCompatibility = {supportedRuntime}
});

SKSEPluginQuery(const SKSE::QueryInterface* skse, SKSE::PluginInfo* pluginInfo)
{
    if (!SupportsRuntime(skse) || !pluginInfo) {
        return false;
    }
    pluginInfo->infoVersion = SKSE::PluginInfo::kVersion;
    pluginInfo->name = SKSEPlugin_Version.GetName().data();
    pluginInfo->version = SKSEPlugin_Version.GetVersion().pack();
    return true;
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    if (!SupportsRuntime(load) || REL::Module::IsVR() || REL::Module::get().version() != supportedRuntime ||
        !provider.Initialize(load, true)) {
        return false;
    }
    const auto* messaging = SKSE::GetMessagingInterface();
    return messaging && messaging->RegisterListener(OnMessage);
}
