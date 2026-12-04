// Read-only locomotion samples for the exact flat Skyrim runtime.
#include "OwnedSnapshotProvider.h"
#include "SEDirectPump.h"
#include "SEExistingHandle.h"

#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

#include <cmath>
#include <cstdint>
#include <format>

namespace {
using autotest::observation::Json;

constexpr auto supportedRuntime = SKSE::RUNTIME_SSE_1_7_104;
constexpr std::uint32_t playerForm = 0x00000014;
constexpr std::uint32_t playerBase = 0x00000007;

bool SupportsRuntime(const SKSE::QueryInterface* skse)
{
    return skse && !skse->IsEditor() && skse->RuntimeVersion() == supportedRuntime;
}

bool BlockingMenu(RE::UI& ui)
{
    return ui.IsModalMenuOpen() || ui.IsItemMenuOpen() || ui.IsApplicationMenuOpen() ||
           ui.IsMenuOpen(RE::MainMenu::MENU_NAME) || ui.IsMenuOpen(RE::LoadingMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::RaceSexMenu::MENU_NAME) || ui.IsMenuOpen(RE::MessageBoxMenu::MENU_NAME) ||
           ui.IsMenuOpen(RE::FaderMenu::MENU_NAME) || ui.IsMenuOpen(RE::DialogueMenu::MENU_NAME);
}

struct LocomotionPolicy {
    static constexpr auto kind = "autotest_se_locomotion";
    static constexpr auto version = "1.0.0";
    static constexpr auto RunPump = &autotest::observation::SEDirectPump::Run;
    static constexpr auto descriptor = R"json({
        "description": "Read the player, locomotion, position and UI in one Skyrim SE main-thread sample.",
        "readOnly": true,
        "inputSchema": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "action"],
            "properties": {
                "kind": {"const": "autotest_se_locomotion"},
                "action": {"enum": ["snapshot", "capabilities"]},
                "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
                "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
            }
        }
    })json";

    static void Describe(Json& reply)
    {
        reply["protocol"] = "player-locomotion/1";
        reply["edition"] = "se";
        reply["runtimeVersion"] = "1.7.104.0";
    }

    static const char* Sample(Json& reply)
    {
        auto* player = RE::PlayerCharacter::GetSingleton();
        auto* ui = RE::UI::GetSingleton();
        const auto* main = RE::Main::GetSingleton();
        if (!player || !ui || !main || player->GetFormID() != playerForm ||
            player->IsDeleted() || player->IsDisabled() || !player->Get3D(false)) {
            return "loaded_player_or_ui_unavailable";
        }

        const auto* base = player->GetActorBase();
        const auto* cell = player->GetParentCell();
        const auto handle = autotest::observation::ReadExistingSEHandle(*player);
        if (!base || base->GetFormID() != playerBase || !handle) {
            return "exact_player_identity_unavailable";
        }
        if (!cell || !cell->IsAttached() || !cell->GetFormID()) {
            return "attached_player_cell_unavailable";
        }

        const auto position = player->GetPosition();
        if (!(std::isfinite(position.x) && std::isfinite(position.y) && std::isfinite(position.z))) {
            return "finite_player_position_unavailable";
        }
        const auto* worldspace = player->GetWorldspace();
        const auto worldspaceForm = worldspace ? worldspace->GetFormID() : 0;
        // ActorState is a versioned subobject. Use the runtime accessor for SE 1.7.104.
        const auto* actorState = player->AsActorState();

        reply["units"] = "skyrim_engine_units";
        reply["player"] = {
            {"formId", std::format("0x{:08X}", playerForm)},
            {"baseFormId", std::format("0x{:08X}", playerBase)},
            {"runtimeHandle", handle}, {"loaded3D", true},
            {"position", Json::array({position.x, position.y, position.z})}
        };
        reply["cell"] = {
            {"formId", std::format("0x{:08X}", cell->GetFormID())},
            {"worldspaceFormId", std::format("0x{:08X}", worldspaceForm)}
        };
        reply["locomotion"] = {
            {"swimming", actorState->IsSwimming()}, {"moving", player->IsMoving()}
        };
        reply["ui"] = {
            {"paused", ui->GameIsPaused()}, {"blockingMenu", BlockingMenu(*ui)},
            {"freezeTime", main->GetRuntimeData().freezeTime}
        };
        return nullptr;
    }
};

autotest::observation::Provider<LocomotionPolicy> provider;

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    provider.OnMessage(message);
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestSELocomotionObserver",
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
