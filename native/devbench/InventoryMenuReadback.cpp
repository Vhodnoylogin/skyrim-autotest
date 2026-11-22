#include "InventoryMenuReadback.h"

#include "MainThread.h"
#include "ToolRegistry.h"

#include <RE/I/InventoryEntryData.h>
#include <RE/I/InventoryMenu.h>
#include <RE/I/ItemList.h>
#include <RE/T/TESBoundObject.h>
#include <RE/U/UI.h>

#include <chrono>
#include <format>
#include <utility>

namespace dvb::InventoryMenuReadback {
namespace {
json ObserveInventory(const json&, const ToolContext&) {
    return MainThread::RunAndWait([]() -> json {
        auto* ui = RE::UI::GetSingleton();
        if (!ui) {
            throw ToolError(503, "Native UI state is unavailable");
        }

        const auto menu = ui->GetMenu<RE::InventoryMenu>();
        const bool open = menu && menu->OnStack();
        json observation{
            {"contract", "devbench.inventory_menu"}, {"schemaVersion", 1},
            {"phase", "skse_ui_task"}, {"worldPaused", ui->GameIsPaused()},
            {"inventory", {{"open", open}, {"selection", {{"status", "closed"}}}}}
        };
        if (!open) {
            return observation;
        }

        auto& inventory = observation["inventory"];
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
    descriptor.description = "Read native UI pause, InventoryMenu flags and selected base FormID in one UI task.";
    descriptor.inputSchema = {{"type", "object"}, {"properties", json::object()}};
    registry.Register(std::move(descriptor), &ObserveInventory);
}
}
