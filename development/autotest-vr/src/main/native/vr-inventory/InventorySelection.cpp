// Optional Skyrim VR native UI readback over the public DevBench SDK.
#include "DevBenchHost.h"
#include "InventorySelection.h"

#include <RE/C/ControlMap.h>
#include <RE/I/InventoryEntryData.h>
#include <RE/I/InventoryMenu.h>
#include <RE/I/ItemList.h>
#include <RE/M/Misc.h>
#include <RE/S/Setting.h>

#include <Windows.h>
#include <atomic>
#include <chrono>
#include <cstring>
#include <format>
#include <future>
#include <memory>
#include <nlohmann/json.hpp>

namespace
{
using namespace autotest::vr_inventory;
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
constexpr REL::Version SkseRuntime{1, 4, 15, 1};
constexpr auto GameRuntime = SKSE::RUNTIME_VR_1_4_15;
constexpr auto Deadline = std::chrono::milliseconds(1500);
std::atomic_flag pending;

Json Error(std::string_view reason)
{
    return {{"ok", false}, {"contract", Contract}, {"reason", reason}};
}

bool IsStockMenu(const RE::IMenu& menu)
{
    constexpr auto expected = RE::InventoryMenu::VTABLE[0];
    const REL::Relocation<std::uintptr_t> inventoryVtable{expected};
    std::uintptr_t actual{};
    std::memcpy(&actual, std::addressof(menu), sizeof(actual));
    return actual == inventoryVtable.address();
}

Json ReadSelection(const RE::InventoryMenu& menu)
{
    const auto* list = menu.GetRuntimeData().itemList;
    if (!list || list->updatePending || !list->root.IsObject()) {
        return {{"status", "unavailable"}, {"reason", "item_list_unavailable_or_updating"}};
    }
    RE::GFxValue index;
    const auto slot = list->root.GetMember("selectedIndex", &index) && index.IsNumber() ?
        SelectedIndex(index.GetNumber(), list->items.size()) : std::nullopt;
    const auto* row = slot ? list->items[*slot] : nullptr;
    RE::GFxValue selected;
    if (!row || !list->root.GetMember("selectedEntry", &selected) ||
        !selected.IsObject() || !row->obj.IsObject() || !(selected == row->obj)) {
        return {{"status", "unavailable"}, {"reason", "selected_movie_row_not_bound_to_native_item"}};
    }
    const auto* entry = row->data.objDesc;
    const auto* form = entry ? entry->object : nullptr;
    const auto id = form ? form->GetFormID() : 0;
    if (!id || RE::TESForm::LookupByID(id) != form) {
        return {{"status", "unavailable"}, {"reason", "selected_form_unavailable"}};
    }
    return {{"status", "selected"}, {"formId", std::format("0x{:08X}", id)},
            {"formType", RE::FormTypeToString(form->GetFormType())}};
}

Json Unavailable(std::string_view reason)
{
    return {{"status", "unavailable"}, {"reason", reason}};
}

std::optional<RE::FormID> EquippedFormId(const RE::TESForm* form)
{
    if (!form) {
        return RE::FormID{0};
    }
    const auto id = form->GetFormID();
    if (!id || RE::TESForm::LookupByID(id) != form) {
        return std::nullopt;
    }
    return id;
}

Json ReadEquippedHands(const RE::PlayerCharacter& player)
{
    if (!player.GetActorRuntimeData().currentProcess) {
        return Unavailable("player_process_unavailable");
    }
    const auto left = EquippedFormId(player.GetEquippedObject(true));
    const auto right = EquippedFormId(player.GetEquippedObject(false));
    if (!left || !right) {
        return Unavailable("equipped_form_unavailable");
    }
    const auto slot = [](RE::FormID id) -> Json {
        return id ? Json(std::format("0x{:08X}", id)) : Json(nullptr);
    };
    return {{"status", "observed"}, {"left", slot(*left)}, {"right", slot(*right)}};
}

bool HasBinding(const RE::ControlMap::InputContext& context, RE::INPUT_DEVICE device,
                std::string_view expectedEvent, std::uint16_t expectedKey)
{
    const auto& mappings = context.deviceMappings[static_cast<std::size_t>(device)];
    if (mappings.size() > 256) {
        return false;
    }
    UniqueBindingCheck check{expectedKey};
    for (const auto& mapping : mappings) {
        check.Observe(mapping.eventID == expectedEvent, mapping.inputKey, mapping.modifier, mapping.linked);
    }
    return check.Matches();
}

std::optional<bool> ReadLeftHandedMode()
{
    const auto* handedness = RE::GetINISetting("bLeftHandedMode:VRInput");
    return handedness && handedness->GetType() == RE::Setting::Type::kBool ?
        std::optional{handedness->GetBool()} : std::nullopt;
}

Json ReadViveEquip()
{
    constexpr std::uint16_t trigger = 0x21;
    const auto leftHanded = ReadLeftHandedMode();
    if (!leftHanded) {
        return Unavailable("left_handed_mode_unavailable");
    }
    const auto* controls = RE::ControlMap::GetSingleton();
    const auto* itemMenu = controls ? controls->controlMap[RE::ControlMap::InputContextID::kItemMenu] : nullptr;
    if (!itemMenu ||
        !HasBinding(*itemMenu, RE::INPUT_DEVICE::kVivePrimary, "RightEquip", trigger) ||
        !HasBinding(*itemMenu, RE::INPUT_DEVICE::kViveSecondary, "LeftEquip", trigger)) {
        return Unavailable("item_menu_trigger_mapping_unavailable");
    }
    return {{"status", "observed"}, {"leftHanded", *leftHanded}};
}

Json ReadViveReady()
{
    constexpr auto event = "Tween Or Ready Weapon";
    constexpr std::uint16_t key = 1;
    const auto leftHanded = ReadLeftHandedMode();
    if (!leftHanded) {
        return Unavailable("left_handed_mode_unavailable");
    }
    const auto* controls = RE::ControlMap::GetSingleton();
    const auto* gameplay = controls ? controls->controlMap[RE::ControlMap::InputContextID::kGameplay] : nullptr;
    if (!gameplay || !HasBinding(*gameplay, RE::INPUT_DEVICE::kVivePrimary, event, key)) {
        return Unavailable("gameplay_ready_mapping_unavailable");
    }
    return {{"status", "observed"}, {"leftHanded", *leftHanded}, {"event", event}, {"key", key}};
}

Json Sample()
{
    auto* ui = RE::UI::GetSingleton();
    const auto* player = RE::PlayerCharacter::GetSingleton();
    const auto* cell = player && player->GetFormID() == 0x14 ? player->GetParentCell() : nullptr;
    if (!ui || !cell || !cell->GetFormID()) {
        return Error("ui_or_player_cell_unavailable");
    }

    static std::uint64_t sampleId{};
    const auto menu = ui->GetMenu(RE::InventoryMenu::MENU_NAME);
    const bool open = menu && menu->OnStack();
    Json selection{{"status", "closed"}};
    if (open) {
        selection = IsStockMenu(*menu.get()) ? ReadSelection(static_cast<const RE::InventoryMenu&>(*menu.get())) :
            Json{{"status", "unavailable"}, {"reason", "unexpected_native_inventory_menu_type"}};
    }
    Json reply{{"ok", true}, {"contract", Contract}, {"phase", "skse_ui_task"},
               {"sampleId", ++sampleId}, {"worldCellFormId", std::format("0x{:08X}", cell->GetFormID())},
               {"worldPaused", ui->GameIsPaused()},
               {"inventory", {{"open", open}, {"selection", std::move(selection)}}}};
    try {
        reply["equippedHands"] = ReadEquippedHands(*player);
    } catch (...) {
        reply["equippedHands"] = Unavailable("equipment_read_failed");
    }
    try {
        reply["viveEquip"] = ReadViveEquip();
    } catch (...) {
        reply["viveEquip"] = Unavailable("vive_equip_read_failed");
    }
    try {
        reply["viveReady"] = ReadViveReady();
    } catch (...) {
        reply["viveReady"] = Unavailable("vive_ready_read_failed");
    }
    return reply;
}

struct Request
{
    Clock::time_point expiry;
    std::promise<Json> reply;
};

void CompleteOnUi(const std::shared_ptr<Request>& request)
{
    struct Slot {
        ~Slot() { pending.clear(std::memory_order_release); }
    } slot;
    if (!BeforeDeadline(Clock::now(), request->expiry)) {
        return;
    }
    try {
        request->reply.set_value(Sample());
    } catch (...) {
        request->reply.set_exception(std::current_exception());
    }
}

Json ScheduleRead()
{
    const auto* tasks = SKSE::GetTaskInterface();
    if (!tasks) {
        return Error("ui_task_interface_unavailable");
    }
    auto request = std::make_shared<Request>();
    request->expiry = Clock::now() + Deadline;
    auto future = request->reply.get_future();
    if (pending.test_and_set(std::memory_order_acquire)) {
        return Error("ui_read_busy");
    }
    try {
        tasks->AddUITask([request] { CompleteOnUi(request); });
    } catch (...) {
        pending.clear(std::memory_order_release);
        throw;
    }
    if (future.wait_until(request->expiry) != std::future_status::ready ||
        !BeforeDeadline(Clock::now(), request->expiry)) {
        return Error("ui_read_timeout");
    }
    return future.get();
}

void Observe(void*, const char* payload, void* sink, DevBenchAPI::WriteFn write)
{
    std::string output;
    try {
        const auto args = payload ? Json::parse(payload, nullptr, false) : Json{};
        const bool exact = args.is_object() && args.size() == 1 &&
            args.contains("kind") && args["kind"].is_string() && args["kind"].get<std::string>() == Kind;
        output = (exact ? ScheduleRead() : Error("invalid_request")).dump();
    } catch (...) {
        write(sink, R"({"ok":false,"contract":"autotest.vr.inventory-selection/1","reason":"ui_read_failed"})");
        return;
    }
    write(sink, output.c_str());
}

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    if (!message || message->type != SKSE::MessagingInterface::kPostPostLoad) {
        return;
    }
    try {
        auto* host = SkyrimAutotest::CompatibleHost();
        if (!host || !host->RegisterToolExtension("inspect", Kind, Descriptor, Observe, nullptr)) {
            OutputDebugStringA("AutotestVRInventorySelection: inspect registration unavailable.\n");
        }
    } catch (...) {
        // A missing or failed registration leaves this inspect kind unavailable.
    }
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 2, 0, 0},
    .Name = "AutotestVRInventorySelection",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = {GameRuntime}
});

SKSEPluginQuery(const SKSE::QueryInterface* skse, SKSE::PluginInfo* info)
{
    if (!skse || !info || skse->IsEditor() || skse->RuntimeVersion() != SkseRuntime) {
        return false;
    }
    info->infoVersion = SKSE::PluginInfo::kVersion;
    info->name = SKSEPlugin_Version.GetName().data();
    info->version = SKSEPlugin_Version.GetVersion().pack();
    return true;
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    try {
        if (!load || load->IsEditor() || load->RuntimeVersion() != SkseRuntime ||
            !REL::Module::IsVR() || REL::Module::get().version() != GameRuntime) {
            return false;
        }
        SKSE::Init(load);
        const auto* messaging = SKSE::GetMessagingInterface();
        return messaging && messaging->RegisterListener(OnMessage);
    } catch (...) {
        return false;
    }
}
