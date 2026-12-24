#pragma once

#include "GameState.h"
#include "MainThread.h"
#include "ToolRegistry.h"

#include <RE/Skyrim.h>
#include <SKSE/Interfaces.h>
#include <SKSE/Version.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <functional>
#include <future>
#include <mutex>
#include <optional>

namespace dvb::SEGameplayLook {
using Clock = std::chrono::steady_clock;
using Submit = std::future<json> (*)(std::function<json()>, std::optional<Clock::time_point>);
using UserEvent = const RE::BSFixedString& (*)();

inline constexpr auto contract = "devbench-se-look-input/1";
inline constexpr auto injection = "Skyrim.BSInputEventQueue.MouseMoveEvent";
inline constexpr int maximumDelta = 64;
inline constexpr int minimumTimeout = 100;
inline constexpr int maximumTimeout = 1000;
inline constexpr std::int64_t maximumCell = 0xFFFFFFFF;

inline std::atomic<std::uint64_t> worldEpoch{0};
inline std::atomic<bool> loading{false};
inline std::mutex pulseMutex;

inline bool SupportsRuntime()
{
    return !REL::Module::IsVR() && REL::Module::get().version() == SKSE::RUNTIME_SSE_1_7_104;
}

inline void Lifecycle(std::uint32_t type)
{
    using Message = SKSE::MessagingInterface;
    if (type == Message::kPreLoadGame) {
        loading.store(true);
        worldEpoch.fetch_add(1);
    } else if (type == Message::kNewGame || type == Message::kPostLoadGame) {
        worldEpoch.fetch_add(1);
        loading.store(false);
    }
}

inline std::int64_t ReadInteger(const json& args, const char* key, std::int64_t minimum, std::int64_t maximum)
{
    const auto value = args.find(key);
    if (value != args.end() && value->is_number_integer()) {
        if (value->is_number_unsigned() && value->get<std::uint64_t>() > static_cast<std::uint64_t>(maximum))
            throw ToolError(400, std::string(key) + " is outside the declared integer bounds");
        const auto number = value->get<std::int64_t>();
        if (minimum <= number && number <= maximum)
            return number;
    }
    throw ToolError(400, std::string(key) + " is outside the declared integer bounds");
}

inline bool ValidNonce(std::string_view nonce)
{
    return nonce.size() == 32 && std::all_of(nonce.begin(), nonce.end(), [](char c) {
        return ('0' <= c && c <= '9') || ('a' <= c && c <= 'f');
    });
}

inline bool LookAvailable(std::uint32_t expectedCell)
{
    auto* player = RE::PlayerCharacter::GetSingleton();
    auto* cell = player ? player->GetParentCell() : nullptr;
    const auto* camera = RE::PlayerCamera::GetSingleton();
    const auto* controls = RE::ControlMap::GetSingleton();
    const auto* playerControls = RE::PlayerControls::GetSingleton();
    const auto* main = RE::Main::GetSingleton();
    auto* ui = RE::UI::GetSingleton();
    if (!cell || !cell->IsAttached() || cell->GetFormID() != expectedCell ||
        !player->Get3D(false) || player->IsDeleted() || player->IsDisabled() ||
        !camera || !camera->IsInFirstPerson() || camera->IsInFreeCameraMode() ||
        !controls || !controls->IsLookingControlsEnabled() ||
        !playerControls || playerControls->blockPlayerInput ||
        !main || !ui || ui->GameIsPaused() ||
        ui->IsModalMenuOpen() || ui->IsItemMenuOpen() || ui->IsApplicationMenuOpen() ||
        ui->IsMenuOpen(RE::Console::MENU_NAME) || ui->IsMenuOpen(RE::MainMenu::MENU_NAME) ||
        ui->IsMenuOpen(RE::LoadingMenu::MENU_NAME) || ui->IsMenuOpen(RE::RaceSexMenu::MENU_NAME) ||
        ui->IsMenuOpen(RE::MessageBoxMenu::MENU_NAME) || ui->IsMenuOpen(RE::FaderMenu::MENU_NAME) ||
        ui->IsMenuOpen(RE::DialogueMenu::MENU_NAME))
        return false;
    const auto& mainState = main->GetRuntimeData();
    if (mainState.quitGame || mainState.resetGame || mainState.fullReset ||
        mainState.reloadContent || mainState.freezeTime || mainState.freezeNextFrame)
        return false;
    return std::none_of(ui->menuStack.begin(), ui->menuStack.end(), [](const auto& menu) {
        return menu && (menu->UsesCursor() || menu->UsesMenuContext() || menu->FreezeFramePause());
    });
}

inline json Pulse(const json& args, const std::atomic<bool>& inputReady, Submit submit, UserEvent userEvent)
{
    if (args.size() != 6 || !args.contains("requestNonce") || !args["requestNonce"].is_string())
        throw ToolError(400, "pulse requires dx, dy, timeoutMs, requestNonce and expectedCellId");
    const auto nonce = args["requestNonce"].get<std::string>();
    if (!ValidNonce(nonce))
        throw ToolError(400, "requestNonce must be 32 lowercase hexadecimal characters");
    const auto dx = static_cast<std::int32_t>(ReadInteger(args, "dx", -maximumDelta, maximumDelta));
    const auto dy = static_cast<std::int32_t>(ReadInteger(args, "dy", -maximumDelta, maximumDelta));
    const auto timeout = ReadInteger(args, "timeoutMs", minimumTimeout, maximumTimeout);
    const auto cell = static_cast<std::uint32_t>(ReadInteger(args, "expectedCellId", 1, maximumCell));
    if (dx == 0 && dy == 0)
        throw ToolError(400, "relative look pulse requires a nonzero delta");
    if (!inputReady.load())
        throw ToolError(503, "SE look input poll is not ready");
    std::unique_lock lock(pulseMutex, std::try_to_lock);
    if (!lock.owns_lock())
        throw ToolError(409, "another relative look pulse is in progress");

    const auto epoch = worldEpoch.load();
    if (loading.load())
        throw ToolError(409, "relative look pulse cancelled during gameplay transition");
    const auto deadline = Clock::now() + std::chrono::milliseconds(timeout);
    auto completion = submit([=]() -> json {
        if (Clock::now() >= deadline || loading.load() || worldEpoch.load() != epoch)
            throw ToolError(409, "relative look pulse expired or crossed a gameplay transition");
        if (!LookAvailable(cell))
            throw ToolError(409, "expected cell and unpaused first-person looking controls are required");
        auto* queue = RE::BSInputEventQueue::GetSingleton();
        const auto frame = game::CurrentFrame();
        if (!queue || frame < 0)
            throw ToolError(503, "Skyrim input queue or engine frame unavailable");
        if (queue->mouseEventCount >= RE::BSInputEventQueue::MAX_MOUSE_EVENTS)
            throw ToolError(409, "Skyrim mouse input queue is full in this frame");
        auto* previousTail = queue->GetQueueTail();
        if (Clock::now() >= deadline)
            throw ToolError(409, "relative look pulse expired before enqueue");
        queue->AddMouseMoveEvent(dx, dy, userEvent());
        auto* tail = queue->GetQueueTail();
        if (!tail || tail == previousTail || queue->mouseEventCount != 1)
            throw ToolError(503, "new Skyrim mouse queue entry was not verified");
        // The cached payload Init writes the counts/user event. Set the exact event tags.
        tail->device = RE::INPUT_DEVICE::kMouse;
        tail->eventType = RE::INPUT_EVENT_TYPE::kMouseMove;
        return {{ "contract", contract }, { "action", "pulse" }, { "queued", true },
                { "dx", dx }, { "dy", dy }, { "requestNonce", nonce }, { "frame", frame }, { "cellId", cell }};
    }, deadline);
    if (completion.wait_for(std::chrono::milliseconds(0)) != std::future_status::ready)
        throw MainThread::TaskTimeout(true, "relative look pulse started but completion is unknown; do not resend");
    return completion.get();
}

inline void Register(ToolRegistry& registry, const std::atomic<bool>& inputReady, Submit submit, UserEvent userEvent)
{
    if (!SupportsRuntime())
        return;
    ToolDescriptor descriptor;
    descriptor.name = "se_look_input";
    descriptor.description = "Queue one bounded relative mouse move in Skyrim SE first-person gameplay. "
                             "A pulse receipt confirms enqueue only. Use independent world observations for effects.";
    descriptor.inputSchema = {
        { "type", "object" },
        { "additionalProperties", false },
        { "required", json::array({"action"}) },
        { "properties", {
            { "action", {{ "type", "string" }, { "enum", json::array({"capabilities", "pulse"}) }} },
            { "dx", {{ "type", "integer" }, { "minimum", -maximumDelta }, { "maximum", maximumDelta }} },
            { "dy", {{ "type", "integer" }, { "minimum", -maximumDelta }, { "maximum", maximumDelta }} },
            { "timeoutMs", {{ "type", "integer" }, { "minimum", minimumTimeout }, { "maximum", maximumTimeout }} },
            { "expectedCellId", {{ "type", "integer" }, { "minimum", 1 }, { "maximum", maximumCell }} },
            { "requestNonce", {{ "type", "string" }, { "pattern", "^[0-9a-f]{32}$" }} },
        } },
    };
    registry.Register(std::move(descriptor), [&inputReady, submit, userEvent](const json& args, const ToolContext& ctx) {
        const auto& exact = ctx.rawArgs ? *ctx.rawArgs : args;
        if (!exact.is_object() || !exact.contains("action") || !exact["action"].is_string())
            throw ToolError(400, "se_look_input requires an explicit action");
        if (exact["action"] == "capabilities" && exact.size() == 1)
            return json{{ "contract", contract }, { "action", "capabilities" }, { "available", inputReady.load() },
                        { "maximumDeltaCounts", maximumDelta }, { "maximumTimeoutMs", maximumTimeout },
                        { "injection", injection }};
        if (exact["action"] == "pulse")
            return Pulse(exact, inputReady, submit, userEvent);
        throw ToolError(400, "se_look_input expects capabilities or pulse");
    });
}
}
