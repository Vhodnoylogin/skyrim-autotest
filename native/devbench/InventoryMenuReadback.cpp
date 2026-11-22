#include "InventoryMenuReadback.h"

#include "MainThread.h"
#include "ToolRegistry.h"

#include <RE/A/AlchemyItem.h>
#include <RE/C/ControlMap.h>
#include <RE/I/InventoryEntryData.h>
#include <RE/I/InventoryMenu.h>
#include <RE/I/ItemList.h>
#include <RE/P/PlayerCharacter.h>
#include <RE/T/TESBoundObject.h>
#include <RE/T/TESObjectCELL.h>
#include <RE/U/UI.h>
#include <RE/U/UserEvents.h>

#include <algorithm>
#include <charconv>
#include <chrono>
#include <format>
#include <optional>
#include <string>
#include <utility>

namespace dvb::InventoryMenuReadback {
namespace {
void ObserveBinding(json& result, const char* name, const RE::ControlMap& controls,
                    const RE::BSFixedString& event, RE::UserEvents::INPUT_CONTEXT_ID context,
                    const char* contextName) {
    const auto key = controls.GetMappedKey(event, RE::INPUT_DEVICE::kKeyboard, context);
    if (key > 0 && key < 255) {
        result[name] = {{"event", event.c_str()}, {"context", contextName},
                        {"device", "keyboard"}, {"scancode", key}};
    }
}

std::optional<RE::FormID> RequestedItem(const json& args) {
    if (!args.contains("itemFormId")) {
        return std::nullopt;
    }
    const auto& value = args["itemFormId"];
    if (!value.is_string()) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    const auto& text = value.get_ref<const std::string&>();
    RE::FormID id{};
    if (text.size() != 10 || !text.starts_with("0x")) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    const auto* end = text.data() + text.size();
    const auto parsed = std::from_chars(text.data() + 2, end, id, 16);
    if (parsed.ec != std::errc{} || parsed.ptr != end || id == 0 || text != std::format("0x{:08X}", id)) {
        throw ToolError(400, "Expected a canonical Inventory item runtime FormID");
    }
    return id;
}

json ObserveItem(RE::FormID itemId) {
    auto* player = RE::PlayerCharacter::GetSingleton();
    auto* item = RE::TESForm::LookupByID<RE::TESBoundObject>(itemId);
    if (!player || player->GetFormID() != 0x14 || !player->GetParentCell() || !item ||
        !player->GetInventoryChanges(true)) {
        throw ToolError(409, "Native player inventory or exact item is unavailable");
    }

    const auto counts = player->GetInventoryCounts([item](RE::TESBoundObject& candidate) {
        return &candidate == item;
    }, true);  // Use existing inventory data only. Never initialize inventory here.
    const auto found = counts.find(item);
    const auto count = found == counts.end() ? 0 : found->second;
    if (count < 0) {
        throw ToolError(409, "Native exact inventory count is invalid");
    }
    json result{{"formId", std::format("0x{:08X}", item->GetFormID())},
                {"formType", std::string(RE::FormTypeToString(item->GetFormType()))},
                {"count", count}, {"ownerFormId", "0x00000014"}};
    if (const auto* alchemy = item->As<RE::AlchemyItem>()) {
        result["food"] = alchemy->IsFood();
        result["poison"] = alchemy->IsPoison();
    }
    return result;
}

json ObserveInventory(const json& args, const ToolContext&) {
    const auto requestedItem = RequestedItem(args);
    return MainThread::RunAndWait([requestedItem]() -> json {
        static std::uint64_t sampleId = 0;  // Accessed only on the UI task queue.
        auto* ui = RE::UI::GetSingleton();
        if (!ui) {
            throw ToolError(503, "Native UI state is unavailable");
        }

        const auto menu = ui->GetMenu<RE::InventoryMenu>();
        const bool open = menu && menu->OnStack();
        json observation{
            {"contract", "devbench.inventory_menu"}, {"schemaVersion", 1},
            {"phase", "skse_ui_task"}, {"sampleId", ++sampleId}, {"worldPaused", ui->GameIsPaused()},
            {"inventory", {{"open", open}, {"selection", {{"status", "closed"}}}}}
        };
        const auto* player = RE::PlayerCharacter::GetSingleton();
        if (const auto* cell = player && player->GetFormID() == 0x14 ? player->GetParentCell() : nullptr;
            cell && cell->GetFormID() != 0) {
            observation["worldCellFormId"] = std::format("0x{:08X}", cell->GetFormID());
        }
        if (requestedItem) {
            observation["item"] = ObserveItem(*requestedItem);
        }
        auto& inventory = observation["inventory"];
        inventory["inputBlocked"] = !ui->IsShowingMenus() || ui->IsModalMenuOpen() ||
            ui->IsMenuOpen("Console") || std::ranges::any_of(ui->menuStack, [&](const auto& other) {
                return other && other.get() != menu.get() && other->OnStack() &&
                    (other->PausesGame() || other->FreezeFramePause() || other->Modal() ||
                     (!other->AlwaysOpen() && (other->UsesCursor() || other->UsesMenuContext())));
            });
        const auto* controls = RE::ControlMap::GetSingleton();
        const auto* events = RE::UserEvents::GetSingleton();
        if (controls && events) {
            auto& transition = inventory["transitionControls"] = json::object();
            ObserveBinding(transition, "open", *controls, events->quickInventory,
                           RE::UserEvents::INPUT_CONTEXT_ID::kGameplay, "Gameplay");
            ObserveBinding(transition, "close", *controls, events->cancel,
                           RE::UserEvents::INPUT_CONTEXT_ID::kMenuMode, "MenuMode");
            if (open) {
                ObserveBinding(inventory, "activation", *controls, events->accept,
                               RE::UserEvents::INPUT_CONTEXT_ID::kMenuMode, "MenuMode");
            }
        }
        if (!open) {
            return observation;
        }

        inventory["pausesGame"] = menu->PausesGame();
        inventory["freezeFramePause"] = menu->FreezeFramePause();
        auto& selection = inventory["selection"];
        selection["status"] = "unavailable";

        auto* list = menu->GetRuntimeData().itemList;
        if (!list || list->updatePending || !list->root.IsObject()) {
            selection["reason"] = "item_list_unavailable_or_updating";
            return observation;
        }
        const auto* item = list->GetSelectedItem();
        const auto* entry = item ? item->data.objDesc : nullptr;
        const auto* object = entry ? entry->object : nullptr;
        const auto formId = object ? object->GetFormID() : 0;
        if (!formId) {
            selection["reason"] = "selected_form_unavailable";
            return observation;
        }
        selection = {{"status", "selected"}, {"formId", std::format("0x{:08X}", formId)}};
        return observation;
    }, std::chrono::milliseconds(1500), nullptr, MainThread::Queue::kUi);
}
}

void Register(ToolRegistry& registry) {
    ToolDescriptor descriptor;
    descriptor.name = "inventory_menu";
    descriptor.readOnly = true;
    descriptor.description = "Read native InventoryMenu state, control mappings, selection and optional exact player item count in one UI task.";
    descriptor.inputSchema = {{"type", "object"}, {"properties", {{"itemFormId", {{"type", "string"}}}}}};
    registry.Register(std::move(descriptor), &ObserveInventory);
}
}
