// Authored bounded engine-event evidence. No hit/damage or absence oracle.
#include "EngineHitWitness.h"
#include "EngineHitBuffer.h"
#include "MainThread.h"
#include "ToolRegistry.h"

#include <RE/Skyrim.h>
#include <Windows.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <format>
#include <limits>
#include <mutex>
#include <string>
#include <string_view>

namespace dvb::EngineHitWitness {
namespace {
constexpr char contract[] = "devbench-engine-hit/1";
constexpr std::uint32_t playerForm = 0x14;
constexpr std::size_t maximumCaptureIds = 64;

struct Capture {
    bool exists{}, closed{};
    std::string id;
    std::uint64_t epoch{}, armed{}, deadline{}, frequency{}, closedAt{}, lossStart{}, finalLoss{};
    std::uint32_t targetForm{}, playerHandle{}, targetHandle{};
    RE::NiPointer<RE::TESObjectREFR> player, target;
    HitBuffer buffer;
};
struct Shared {
    std::mutex mutex;
    std::atomic<bool> installed{false}, installing{false}, loading{true}, active{false};
    std::atomic<std::uint64_t> epoch{0}, callbackLoss{0}, callbacks{0};
    Capture capture;
    std::array<std::array<char, 32>, maximumCaptureIds> consumed{};
    std::size_t consumedCount{};
};
Shared& State() {
    // Process lifetime: no late static destructor releases game objects after
    // engine shutdown. At most two references are retained until finish/lifecycle.
    static auto* state = new Shared;
    return *state;
}
void Lost(Shared& state) noexcept {
    auto old = state.callbackLoss.load(std::memory_order_relaxed);
    while (old != std::numeric_limits<std::uint64_t>::max() &&
           !state.callbackLoss.compare_exchange_weak(old, old + 1, std::memory_order_relaxed)) {}
}
bool Qpc(std::uint64_t& result) noexcept {
    LARGE_INTEGER value{};
    if (!QueryPerformanceCounter(&value) || value.QuadPart <= 0) return false;
    result = static_cast<std::uint64_t>(value.QuadPart);
    return true;
}
std::uint64_t Now() {
    std::uint64_t value{};
    if (!Qpc(value)) throw ToolError(503, "Engine hit QPC is unavailable");
    return value;
}
std::string Form(std::uint32_t id) { return std::format("0x{:08X}", id); }
bool Token(const std::string& text) {
    return text.size() == 32 && text.find_first_not_of("0123456789abcdef") == std::string::npos;
}
std::uint32_t Target(const json& args) {
    if (!args.contains("targetRef") || !args.at("targetRef").is_string())
        throw ToolError(400, "Exact dynamic targetRef required");
    const auto text = args.at("targetRef").get<std::string>();
    if (text.size() != 10 || !text.starts_with("0xFF"))
        throw ToolError(400, "targetRef must be 0xFF followed by six hexadecimal digits");
    std::uint32_t id{};
    const auto parsed = std::from_chars(text.data() + 2, text.data() + text.size(), id, 16);
    if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() || (id >> 24) != 0xff)
        throw ToolError(400, "Exact dynamic targetRef required");
    return id;
}
json Envelope(std::string_view action, std::uint64_t epoch) {
    FILETIME birth{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &birth, &exit, &kernel, &user))
        throw ToolError(503, "Engine hit process birth identity unavailable");
    const auto created = (std::uint64_t(birth.dwHighDateTime) << 32) | birth.dwLowDateTime;
    if (!created) throw ToolError(503, "Engine hit process birth identity unavailable");
    return {{"contract", contract}, {"action", action}, {"pid", GetCurrentProcessId()},
            {"processCreatedFileTime100ns", created}, {"worldEpoch", epoch}};
}
json CaptureReply(std::string_view action, const Capture& capture) {
    auto out = Envelope(action, capture.epoch);
    out.update({{"captureId", capture.id}, {"player", {{"form", Form(playerForm)}, {"handle", capture.playerHandle}}},
                {"target", {{"form", Form(capture.targetForm)}, {"handle", capture.targetHandle}}},
                {"armedQpc", capture.armed}, {"deadlineQpc", capture.deadline}, {"qpcFrequency", capture.frequency}});
    return out;
}

class HitSink final : public RE::BSTEventSink<RE::TESHitEvent> {
public:
    RE::BSEventNotifyControl ProcessEvent(const RE::TESHitEvent* event,
        RE::BSTEventSource<RE::TESHitEvent>*) noexcept override {
        if (!event) return RE::BSEventNotifyControl::kContinue;
        auto& state = State();
        state.callbacks.fetch_add(1, std::memory_order_acq_rel);
        struct Exit {
            Shared& state;
            ~Exit() { state.callbacks.fetch_sub(1, std::memory_order_release); }
        } exit{state};
        if (!state.active.load(std::memory_order_acquire)) return RE::BSEventNotifyControl::kContinue;
        // Event dispatch does not establish a main-thread guarantee. No JSON,
        // allocation, engine lookup/handle creation, game query or blocking lock.
        std::unique_lock lock(state.mutex, std::try_to_lock);
        if (!lock.owns_lock()) {
            Lost(state);  // Pair is unknown when contended: conservative loss.
            return RE::BSEventNotifyControl::kContinue;
        }
        auto& capture = state.capture;
        if (!state.active.load(std::memory_order_acquire) || !capture.exists || capture.closed ||
            state.loading.load() || state.epoch.load() != capture.epoch)
            return RE::BSEventNotifyControl::kContinue;
        if (event->cause.get() != capture.player.get() || event->target.get() != capture.target.get())
            return RE::BSEventNotifyControl::kContinue;
        std::uint64_t now{};
        if (!Qpc(now) || now < capture.armed) {
            Lost(state);
            return RE::BSEventNotifyControl::kContinue;
        }
        if (now > capture.deadline) return RE::BSEventNotifyControl::kContinue;
        capture.buffer.Push({0, now, playerForm, capture.targetForm, event->source,
                             event->projectile, event->flags.underlying()});
        return RE::BSEventNotifyControl::kContinue;
    }
};
HitSink& Sink() { static auto* sink = new HitSink; return *sink; }

json Arm(const std::string& id, std::uint32_t targetId, std::uint32_t maximumMs) {
    auto& state = State();
    const auto epoch = state.epoch.load();
    if (!state.installed.load() || state.loading.load() || epoch == 0)
        throw ToolError(409, "Engine hit sink or current loaded epoch unavailable");
    auto* player = RE::PlayerCharacter::GetSingleton();
    auto* form = RE::TESForm::LookupByID(targetId);
    auto* target = form ? form->As<RE::Actor>() : nullptr;
    auto* ui = RE::UI::GetSingleton();
    auto* cell = player ? player->GetParentCell() : nullptr;
    if (!player || player->GetFormID() != playerForm || !target || target == player ||
        target->IsDeleted() || target->IsDisabled() || !player->Get3D(false) || !target->Get3D(false) ||
        !cell || !cell->IsAttached() || target->GetParentCell() != cell || !ui || ui->GameIsPaused() ||
        ui->IsMenuOpen("Main Menu") || ui->IsMenuOpen("Loading Menu") || ui->IsMenuOpen("RaceSex Menu") ||
        ui->IsMenuOpen("Fader Menu"))
        throw ToolError(409, "Loaded same-cell player and dynamic actor fixture required");
    const auto playerHandle = player->GetHandle().native_handle();
    const auto targetHandle = target->GetHandle().native_handle();
    if (!playerHandle || !targetHandle) throw ToolError(422, "Native actor handles unavailable");
    LARGE_INTEGER frequency{};
    if (!QueryPerformanceFrequency(&frequency) || frequency.QuadPart <= 0)
        throw ToolError(503, "Engine hit QPC frequency unavailable");
    const auto hz = static_cast<std::uint64_t>(frequency.QuadPart);
    constexpr auto maximum = std::numeric_limits<std::uint64_t>::max();
    if (hz > (maximum - 999) / maximumMs) throw ToolError(503, "Engine hit QPC interval overflow");
    const auto span = (hz * maximumMs + 999) / 1000;
    const auto now = Now();
    if (!span || now > maximum - span) throw ToolError(503, "Engine hit QPC deadline overflow");
    std::scoped_lock lock(state.mutex);
    if (state.loading.load() || state.epoch.load() != epoch)
        throw ToolError(409, "Native world changed during engine hit arm preparation");
    if (state.capture.exists && !state.capture.closed)
        throw ToolError(409, "Previous capture must be finished; no rearm or evidence replacement");
    for (std::size_t i = 0; i < state.consumedCount; ++i)
        if (std::equal(id.begin(), id.end(), state.consumed[i].begin()))
            throw ToolError(409, "Engine hit captureId consumed; never rearm");
    if (state.consumedCount == maximumCaptureIds || state.callbackLoss.load() == maximum)
        throw ToolError(409, "Engine hit process-lifetime capture bound exhausted");
    Capture capture;
    capture.exists = true;
    capture.id = id;
    capture.epoch = epoch;
    capture.armed = now;
    capture.deadline = now + span;
    capture.frequency = hz;
    capture.targetForm = targetId;
    capture.playerHandle = playerHandle;
    capture.targetHandle = targetHandle;
    capture.player.reset(player);
    capture.target.reset(target);
    capture.lossStart = state.callbackLoss.load();
    // Construct the reply before installing an active capture. No partial arm on
    // a process-identity/JSON allocation failure; no engine objects cross the wire.
    auto result = CaptureReply("arm", capture);
    std::copy(id.begin(), id.end(), state.consumed[state.consumedCount++].begin());
    state.capture = std::move(capture);
    state.active.store(true, std::memory_order_release);
    return result;
}
json Finish(const std::string& id) {
    auto& state = State();
    std::scoped_lock lock(state.mutex);
    auto& capture = state.capture;
    if (!capture.exists || capture.id != id || state.loading.load() || capture.epoch != state.epoch.load())
        throw ToolError(409, "Exact current-world hit capture unavailable");
    if (!capture.closed) {
        capture.closedAt = Now();
        state.active.store(false, std::memory_order_release);
        capture.closed = true;
        const auto total = state.callbackLoss.load(std::memory_order_acquire);
        capture.finalLoss = AddLoss(capture.buffer.loss, total - capture.lossStart);
        // An overlapping callback may not yet have recorded its contention loss.
        // Count this uncertain close conservatively; zero cannot hide that race.
        // This is a loss/uncertainty counter, not an exact count of missed hits.
        if (state.callbacks.load(std::memory_order_acquire) != 0)
            capture.finalLoss = AddLoss(capture.finalLoss, 1);
        // Only the game-task/lifecycle side releases retained engine references.
        capture.player.reset();
        capture.target.reset();
    }
    auto result = CaptureReply("finish", capture);
    result.update({{"closedQpc", capture.closedAt}, {"expired", capture.closedAt > capture.deadline},
                   {"lossCount", capture.finalLoss}, {"records", json::array()}});
    for (std::size_t i = 0; i < capture.buffer.count; ++i) {
        const auto& record = capture.buffer.records[i];
        result["records"].push_back({{"sequence", record.sequence}, {"qpcTicks", record.qpcTicks},
            {"causeForm", Form(record.causeForm)}, {"targetForm", Form(record.targetForm)},
            {"sourceForm", Form(record.sourceForm)}, {"projectileForm", Form(record.projectileForm)},
            {"flags", record.flags}});
    }
    return result;  // Re-reading the same closed receipt never rearms the sink.
}
json Handle(const json& args, const ToolContext&) {
    if (!args.is_object() || !args.contains("action") || !args.at("action").is_string())
        throw ToolError(400, "engine_hits requires an explicit action");
    const auto action = args.at("action").get<std::string>();
    if (action == "capabilities") {
        if (args.size() != 1) throw ToolError(400, "Engine hit capabilities accepts only action");
        auto& state = State();
        auto result = Envelope(action, state.epoch.load());
        result.update({{"installed", state.installed.load()}, {"loading", state.loading.load()},
                       {"maxWindowMs", 5000}, {"capacity", HitBuffer::capacity}});
        return result;
    }
    if (!args.contains("captureId") || !args.at("captureId").is_string() ||
        !Token(args.at("captureId").get<std::string>()))
        throw ToolError(400, "Exact 32-character lowercase hex captureId required");
    const auto id = args.at("captureId").get<std::string>();
    if (action == "finish" && args.size() == 2)
        return MainThread::RunAndWait([id] { return Finish(id); }, std::chrono::milliseconds(1500));
    if (action == "arm" && args.size() == 4 && args.contains("maximumMs")) {
        const auto& duration = args.at("maximumMs");
        if (!duration.is_number_integer() || duration.get<std::int64_t>() < 100 || duration.get<std::int64_t>() > 5000)
            throw ToolError(400, "maximumMs must be an integer100..5000");
        const auto target = Target(args);
        const auto milliseconds = duration.get<std::uint32_t>();
        return MainThread::RunAndWait([id, target, milliseconds] { return Arm(id, target, milliseconds); },
                                     std::chrono::milliseconds(1500));
    }
    throw ToolError(400, "Unsupported engine_hits action or request fields");
}
void Invalidate(bool loading) {
    auto& state = State();
    state.active.store(false, std::memory_order_release);
    state.loading.store(true);
    std::scoped_lock lock(state.mutex);
    ++state.epoch;
    state.capture = Capture{};
    state.loading.store(loading);
}
}

void Register(ToolRegistry& registry) {
    ToolDescriptor descriptor;
    descriptor.name = "engine_hits";
    descriptor.readOnly = false;
    descriptor.description = "Bounded player-to-dynamic-fixture TESHitEvent witness. Arm once, finish/read its receipt. No damage, absence, continuous coverage or input-causality guarantee.";
    descriptor.inputSchema = {{"type", "object"}, {"additionalProperties", false}, {"required", {"action"}},
        {"properties", {{"action", {{"type", "string"}, {"enum", {"capabilities", "arm", "finish"}}}},
            {"captureId", {{"type", "string"}, {"minLength", 32}, {"maxLength", 32}, {"pattern", "^[0-9a-f]{32}$"}}},
            {"targetRef", {{"type", "string"}, {"pattern", "^0xFF[0-9a-fA-F]{6}$"}}},
            {"maximumMs", {{"type", "integer"}, {"minimum", 100}, {"maximum", 5000}}}}}};
    registry.Register(std::move(descriptor), Handle);
}
void OnMessage(SKSE::MessagingInterface::Message* message) {
    if (!message) return;
    try {
        auto& state = State();
        if (message->type == SKSE::MessagingInterface::kDataLoaded && !state.installed.load()) {
            auto* holder = RE::ScriptEventSourceHolder::GetSingleton();
            bool expected = false;
            if (holder && state.installing.compare_exchange_strong(expected, true)) {
                try {
                    holder->AddEventSink<RE::TESHitEvent>(&Sink());
                    state.installed.store(true);
                } catch (...) { state.installing.store(false); throw; }
                state.installing.store(false);
            }
        }
        if (message->type == SKSE::MessagingInterface::kPreLoadGame) Invalidate(true);
        else if (message->type == SKSE::MessagingInterface::kNewGame) Invalidate(false);
        else if (message->type == SKSE::MessagingInterface::kPostLoadGame) {
            if (!message->data) Invalidate(true);
            else {
                if (state.epoch.load() == 0) Invalidate(false);
                else state.loading.store(false);
            }
        }
    } catch (...) {
        // A diagnostic must not unwind into SKSE and disrupt other listeners.
        State().active.store(false);
        State().loading.store(true);
    }
}
}
