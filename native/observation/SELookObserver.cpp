// Read-only first-person gameplay aiming snapshot for Skyrim SE 1.7.104.0.
#include "OwnedSnapshotProvider.h"
#include "SEDirectPump.h"
#include "SEExistingHandle.h"
#include "SECameraBasis.h"

#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

#include <charconv>
#include <cstdint>
#include <format>

namespace {
using autotest::look::Vector;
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

struct LookPolicy {
    static constexpr auto kind = "autotest_se_look";
    static constexpr auto version = "1.0.0";
    static constexpr auto RunPump = &autotest::observation::SEDirectPump::Run;
    static constexpr auto descriptor = R"json({
        "description": "Read one loaded SE target, the native crosshair and the active first-person camera in one main-thread sample.",
        "readOnly": true,
        "inputSchema": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "action"],
            "properties": {
                "kind": {"const": "autotest_se_look"},
                "action": {"enum": ["snapshot", "capabilities"]},
                "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
                "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                "targetFormId": {"type": "string", "pattern": "^0x[0-9a-fA-F]{1,8}$"}
            }
        }
    })json";

    static void Describe(Json& reply)
    {
        reply["protocol"] = "se-gameplay-aim/1";
        reply["edition"] = "se";
        reply["runtimeVersion"] = "1.7.104.0";
        reply["units"] = "skyrim_engine_units";
    }

    static std::uint32_t ParseTarget(const Json& input)
    {
        if (!input.is_string()) {
            return 0;
        }
        const auto& value = input.get_ref<const std::string&>();
        if (value.size() < 3 || value.size() > 10 || !value.starts_with("0x")) {
            return 0;
        }
        std::uint32_t id = 0;
        const auto end = value.data() + value.size();
        const auto parsed = std::from_chars(value.data() + 2, end, id, 16);
        return parsed.ec == std::errc{} && parsed.ptr == end ? id : 0;
    }

    static const char* Sample(Json& reply, std::uint32_t requested)
    {
        auto* player = RE::PlayerCharacter::GetSingleton();
        auto* camera = RE::PlayerCamera::GetSingleton();
        auto* ui = RE::UI::GetSingleton();
        const auto* main = RE::Main::GetSingleton();
        const auto* controls = RE::ControlMap::GetSingleton();
        if (!player || !camera || !camera->cameraRoot || !ui || !main || !controls ||
            !camera->IsInFirstPerson() || camera->IsInFreeCameraMode() || camera->cameraTarget.get().get() != player ||
            ui->GameIsPaused() || BlockingMenu(*ui) || main->GetRuntimeData().freezeTime ||
            !controls->IsLookingControlsEnabled()) {
            return "first_person_gameplay_camera_unavailable";
        }
        if (player->GetFormID() != playerForm || player->IsDeleted() || player->IsDisabled() || !player->Get3D(false)) {
            return "loaded_player_unavailable";
        }
        const auto* playerActorBase = player->GetActorBase();
        const auto playerHandle = autotest::observation::ReadExistingSEHandle(*player);
        const auto* cell = player->GetParentCell();
        if (!playerActorBase || playerActorBase->GetFormID() != playerBase || !playerHandle || !cell ||
            !cell->IsAttached() || !cell->GetFormID()) {
            return "exact_player_cell_unavailable";
        }

        auto* target = RE::TESForm::LookupByID<RE::TESObjectREFR>(requested);
        if (!target || target == player || target->GetFormID() != requested || target->IsDisabled() ||
            target->IsDeleted() || target->GetParentCell() != cell) {
            return "same_cell_target_unavailable";
        }
        const auto* targetBase = target->GetBaseObject();
        const auto targetHandle = autotest::observation::ReadExistingSEHandle(*target);
        const auto* targetRoot = target->Get3D(false);
        if (!targetBase || !targetBase->GetFormID() || !targetHandle || !targetRoot) {
            return "loaded_target_bound_unavailable";
        }
        const auto targetCenter = Point(targetRoot->worldBound.center);
        const auto targetRadius = targetRoot->worldBound.radius;
        if (!autotest::look::Finite(targetCenter) || !std::isfinite(targetRadius) || targetRadius <= 0) {
            return "loaded_target_bound_invalid";
        }

        auto* active = PrimaryCamera(*camera->cameraRoot);
        if (!active) {
            return "unique_camera_node_unavailable";
        }
        const auto origin = Point(active->world.translate);
        const auto basis = CameraBasis(*active, origin);
        if (!basis) {
            return "camera_projection_basis_unverified";
        }

        const auto* pick = RE::CrosshairPickData::GetSingleton();
        const auto current = pick ? pick->GetActiveTarget() : RE::ObjectRefHandle{};
        const auto selected = current ? current.get() : RE::NiPointer<RE::TESObjectREFR>{};
        const auto selectedForm = selected ? selected->GetFormID() : 0;
        const bool available = selected && selectedForm && !selected->IsDisabled() && !selected->IsDeleted() &&
                               selected->GetParentCell() == cell;
        if (pick && pick->GetActiveTarget() != current) {
            return "crosshair_changed_during_snapshot";
        }
        reply["player"] = {{"formId", Form(playerForm)}, {"baseFormId", Form(playerBase)},
                           {"runtimeHandle", playerHandle}, {"cellFormId", Form(cell->GetFormID())}};
        reply["target"] = {{"formId", Form(requested)}, {"baseFormId", Form(targetBase->GetFormID())},
                           {"runtimeHandle", targetHandle}, {"cellFormId", Form(cell->GetFormID())},
                           {"center", targetCenter}, {"radius", targetRadius}};
        reply["camera"] = {{"origin", origin}, {"forward", basis->forward}, {"right", basis->right}, {"up", basis->up}};
        reply["crosshair"] = {{"status", available ? "available" : pick && !current ? "none" : "unavailable"},
                              {"formId", Form(available ? selectedForm : 0)},
                              {"runtimeHandle", available ? current.native_handle() : 0}};
        return nullptr;
    }
};

autotest::observation::Provider<LookPolicy> provider;

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    provider.OnMessage(message);
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestSELookObserver",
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
