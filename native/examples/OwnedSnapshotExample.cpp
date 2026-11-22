// A separate SKSE consumer of the public DevBench extension interface.
#include "DevBenchAPI.h"

#include <Windows.h>
#include <nlohmann/json.hpp>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <exception>
#include <future>
#include <memory>
#include <mutex>
#include <string>
#include <string_view>
#include <utility>

SKSEPluginInfo(
    .Version = {1, 0, 0, 0},
    .Name = "AutotestExampleObserver",
    .Author = "Skyrim Autotest",
    // The sampled TESForm/TESObjectREFR fields precede the versioned 1.6.629 layout.
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = SKSE::VersionIndependence::AddressLibrary
)

namespace {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;
using namespace std::chrono_literals;

constexpr auto provider = "autotest_example_player";
constexpr auto providerVersion = "1.0.0";
constexpr auto contract = "owned-snapshot-v2";
constexpr auto playerFormId = 0x00000014;
constexpr std::uint64_t worldActive = 1;

constexpr auto descriptor = R"json({
    "description": "Read the player reference and position from a fresh SKSE main-thread task.",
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

struct SnapshotRequest {
    std::promise<Json> response;
    std::uint64_t world;
    Clock::time_point deadline;
    std::string nonce;
};

const SKSE::TaskInterface* tasks = nullptr;
DWORD gameThread = 0;
bool registered = false;
std::atomic<std::uint64_t> worldState{0};
std::uint64_t sequence = 0; // Game thread only.
std::mutex pendingMutex;
std::weak_ptr<SnapshotRequest> pendingRead;

Json Envelope(std::uint64_t world)
{
    FILETIME creation{}, exit{}, kernel{}, user{};
    const bool identified = GetProcessTimes(GetCurrentProcess(), &creation, &exit, &kernel, &user) != FALSE;
    const auto birth = (std::uint64_t{creation.dwHighDateTime} << 32) | creation.dwLowDateTime;
    return {
        {"schemaVersion", 2}, {"contract", contract}, {"provider", provider},
        {"providerVersion", providerVersion}, {"ok", identified}, {"readOnly", true},
        {"lifecycleEpoch", world >> 1},
        {"process", {
            {"identityAvailable", identified}, {"pid", GetCurrentProcessId()}, {"createdFileTime100ns", birth}
        }}
    };
}

Json Failure(std::uint64_t world, const char* reason)
{
    auto reply = Envelope(world);
    reply["ok"] = false;
    reply["available"] = false;
    reply["error"] = reason;
    return reply;
}

bool IsNonce(std::string_view nonce)
{
    return nonce.size() == 32 && nonce.find_first_not_of("0123456789abcdef") == std::string_view::npos;
}

Json Observe(const SnapshotRequest& request)
{
    const auto world = worldState.load();
    if (GetCurrentThreadId() != gameThread) {
        return Failure(world, "wrong_task_thread");
    }
    if (Clock::now() >= request.deadline) {
        return Failure(world, "snapshot_deadline_elapsed");
    }
    if (world != request.world || (world & worldActive) == 0) {
        return Failure(world, "world_changed_before_snapshot");
    }

    auto* player = RE::PlayerCharacter::GetSingleton();
    if (!player || player->GetFormID() != playerFormId || !player->GetParentCell()) {
        return Failure(world, "player_reference_unavailable");
    }
    const auto position = player->GetPosition();
    const auto loaded3D = player->Is3DLoaded();
    const auto observed = Clock::now();
    if (!std::isfinite(position.x) || !std::isfinite(position.y) || !std::isfinite(position.z)) {
        return Failure(world, "player_position_nonfinite");
    }

    auto reply = Envelope(world);
    if (reply.at("ok") != true) {
        return Failure(world, "process_identity_unavailable");
    }
    reply["available"] = true;
    reply["units"] = "skyrim_engine_units";
    reply["player"] = {
        {"formId", "0x00000014"}, {"loaded3D", loaded3D},
        {"position", Json::array({position.x, position.y, position.z})}
    };
    reply["sample"] = {
        {"lifecycleEpoch", world >> 1}, {"sequence", ++sequence},
        {"producerMonotonicNs", std::chrono::duration_cast<std::chrono::nanoseconds>(
            observed.time_since_epoch()).count()},
        {"clock", "steady_clock"}, {"phase", "skse_main_thread_task"}, {"requestNonce", request.nonce}
    };
    return reply;
}

Json Snapshot(std::uint64_t world, std::chrono::milliseconds timeout, std::string nonce)
{
    if ((world & worldActive) == 0) {
        return Failure(world, "world_unavailable");
    }
    if (GetCurrentThreadId() == gameThread) {
        return Failure(world, "listener_on_game_thread");
    }

    auto request = std::make_shared<SnapshotRequest>(SnapshotRequest{{}, world, Clock::now() + timeout, std::move(nonce)});
    auto future = request->response.get_future();
    {
        std::scoped_lock lock(pendingMutex);
        // A timed-out queued task still owns its request until SKSE invokes it.
        if (!pendingRead.expired()) {
            return Failure(world, "snapshot_already_pending");
        }
        pendingRead = request;
    }
    tasks->AddTask([request] {
        try {
            request->response.set_value(Observe(*request));
        } catch (...) {
            request->response.set_exception(std::current_exception());
        }
    });
    if (future.wait_until(request->deadline) != std::future_status::ready ||
        Clock::now() >= request->deadline) {
        return Failure(worldState.load(), "snapshot_deadline_elapsed");
    }
    const auto currentWorld = worldState.load();
    if (currentWorld != world) {
        return Failure(currentWorld, "world_changed_after_snapshot");
    }
    return future.get();
}

Json HandleRequest(const char* args)
{
    const auto world = worldState.load();
    const auto input = Json::parse(args ? args : "", nullptr, false);
    if (!input.is_object() || !input.contains("kind") || input.at("kind") != provider ||
        !input.contains("action") || !input.at("action").is_string()) {
        return Failure(world, "invalid_request");
    }
    for (const auto& field : input.items()) {
        const auto& key = field.key();
        if (key != "kind" && key != "action" && key != "timeoutMs" && key != "requestNonce") {
            return Failure(world, "invalid_request_key");
        }
    }
    const auto timeout = input.value("timeoutMs", Json(2000));
    if (!timeout.is_number_integer()) {
        return Failure(world, "invalid_timeout");
    }
    const auto timeoutMs = timeout.get<std::uint64_t>();
    if (timeoutMs < 100 || timeoutMs > 3000) {
        return Failure(world, "invalid_timeout");
    }
    const auto nonce = input.value("requestNonce", Json());
    const auto action = input.at("action").get<std::string>();
    if (action == "capabilities" && !input.contains("requestNonce")) {
        if ((world & worldActive) == 0) {
            return Failure(world, "world_unavailable");
        }
        auto reply = Envelope(world);
        reply["actions"] = Json::array({"capabilities", "snapshot"});
        return reply;
    }
    if (action != "snapshot" || !nonce.is_string() || !IsNonce(nonce.get_ref<const std::string&>())) {
        return Failure(world, "invalid_snapshot_request");
    }
    return Snapshot(world, std::chrono::milliseconds(timeoutMs), nonce.get<std::string>());
}

void Handle(void*, const char* args, void* sink, DevBenchAPI::WriteFn write)
{
    std::string payload;
    try {
        payload = HandleRequest(args).dump();
    } catch (...) {
        // The host's strings and sink are valid only until the callback returns.
        write(sink, R"({"ok":false,"available":false,"error":"example_provider_exception"})");
        return;
    }
    write(sink, payload.c_str());
}

void TransitionWorld(bool active)
{
    // SKSE invokes these lifecycle messages serially on the game thread.
    const auto epoch = (worldState.load() >> 1) + 1;
    worldState.store((epoch << 1) | (active ? worldActive : 0));
}

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    if (!message) {
        return;
    }
    switch (message->type) {
    case SKSE::MessagingInterface::kDataLoaded:
        if (!registered) {
            try {
                gameThread = GetCurrentThreadId();
                auto* host = DevBenchAPI::GetDevBenchInterface001();
                if (host && host->GetBuildNumber() >= 10500) {
                    registered = true;
                    if (!host->RegisterToolExtension("inspect", provider, descriptor, Handle, nullptr)) {
                        OutputDebugStringA("AutotestExampleObserver: DevBench reports duplicate inspect registration.\n");
                    }
                }
            } catch (...) {
                OutputDebugStringA("AutotestExampleObserver: DevBench inspect registration failed.\n");
            }
        }
        break;
    case SKSE::MessagingInterface::kPreLoadGame:
        TransitionWorld(false);
        break;
    case SKSE::MessagingInterface::kPostLoadGame:
        TransitionWorld(message->data != nullptr);
        break;
    case SKSE::MessagingInterface::kNewGame:
        TransitionWorld(true);
        break;
    }
}
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    SKSE::Init(load);
    tasks = SKSE::GetTaskInterface();
    const auto* messaging = SKSE::GetMessagingInterface();
    return tasks && messaging && messaging->RegisterListener(OnMessage);
}
