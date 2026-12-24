// A read-only DevBench inspect provider in a separate, flat Skyrim SKSE DLL.
#include "DevBenchAPI.h"
#include "../observation/SKSETaskThread.h"

#include <Windows.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <exception>
#include <format>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <utility>

namespace {
using Json = nlohmann::json;
using Clock = std::chrono::steady_clock;

constexpr auto supportedRuntime = SKSE::RUNTIME_SSE_1_7_104;
constexpr auto provider = "autotest_se_photography";
constexpr auto providerVersion = "1.1.0";
constexpr auto contract = "owned-snapshot-v2";
constexpr auto protocol = "photography-readback/2";
constexpr auto projectionSource = "primary-flat-ni-camera-world-to-cam";
constexpr auto regionProjection = "bone-segment-aabb/1";
constexpr std::uint32_t playerFormId = 0x14;
constexpr std::uint64_t worldActive = 1;
constexpr std::size_t cameraTreeLimit = 128;
constexpr std::size_t requestLimit = 1024;
constexpr std::size_t boneNameLimit = 128;
constexpr double minimumPadding = 0.25;
constexpr double maximumPadding = 128.0;

constexpr auto descriptor = R"json({
    "description": "Sample the flat Skyrim camera projection and a loaded actor bound in one main-thread task.",
    "readOnly": true,
    "inputSchema": {
        "type": "object",
        "additionalProperties": false,
        "required": ["kind", "action"],
        "properties": {
            "kind": {"const": "autotest_se_photography"},
            "action": {"enum": ["snapshot", "capabilities"]},
            "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
            "actor": {"type": "string", "pattern": "^0x[0-9a-fA-F]{1,8}$"},
            "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
            "region": {
                "type": "object",
                "additionalProperties": false,
                "required": ["bones", "paddingGameUnits"],
                "properties": {
                    "bones": {"type": "array", "minItems": 2, "maxItems": 2,
                              "items": {"type": "string", "minLength": 1, "maxLength": 128}},
                    "paddingGameUnits": {"type": "number", "minimum": 0.25, "maximum": 128.0}
                }
            }
        }
    }
})json";

struct RegionRequest {
    std::array<std::string, 2> bones;
    double padding;
};

struct SnapshotRequest {
    std::promise<Json> response;
    std::uint64_t world;
    Clock::time_point deadline;
    std::uint32_t actor;
    std::string nonce;
    std::optional<RegionRequest> region;
};

const SKSE::TaskInterface* tasks = nullptr;
autotest::observation::SKSETaskThread taskThread;
bool registered = false;
std::atomic<std::uint64_t> worldState{0};
std::uint64_t sequence = 0; // Game thread only.
std::mutex pendingMutex;
std::weak_ptr<SnapshotRequest> pendingRead;

bool SupportsRuntime(const SKSE::QueryInterface* skse)
{
    return skse && !skse->IsEditor() && skse->RuntimeVersion() == supportedRuntime;
}

Json Envelope(std::uint64_t world)
{
    FILETIME creation{}, exit{}, kernel{}, user{};
    const bool identified = GetProcessTimes(GetCurrentProcess(), &creation, &exit, &kernel, &user) != FALSE;
    const auto birth = (std::uint64_t{creation.dwHighDateTime} << 32) | creation.dwLowDateTime;
    return {
        {"schemaVersion", 2}, {"contract", contract}, {"provider", provider},
        {"providerVersion", providerVersion}, {"ok", identified}, {"readOnly", true},
        {"protocol", protocol}, {"edition", "se"}, {"runtimeVersion", "1.7.104.0"},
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

std::uint32_t ParseActor(const Json& field)
{
    if (!field.is_string()) {
        return 0;
    }
    std::string_view text = field.get_ref<const std::string&>();
    if (!text.starts_with("0x") || text.size() < 3 || text.size() > 10) {
        return 0;
    }
    text.remove_prefix(2);
    std::uint32_t result = 0;
    const auto* last = text.data() + text.size();
    const auto [end, error] = std::from_chars(text.data(), last, result, 16);
    return error == std::errc{} && end == last ? result : 0;
}

bool IsNonce(std::string_view nonce)
{
    return nonce.size() == 32 && nonce.find_first_not_of("0123456789abcdef") == std::string_view::npos;
}

std::optional<RegionRequest> ParseRegion(const Json& region)
{
    if (!region.is_object() || region.size() != 2 || !region.contains("bones") ||
        !region.contains("paddingGameUnits") || !region.at("paddingGameUnits").is_number()) {
        return std::nullopt;
    }
    const auto& bones = region.at("bones");
    const auto padding = region.at("paddingGameUnits").get<double>();
    if (!bones.is_array() || bones.size() != 2 || !std::isfinite(padding) ||
        padding < minimumPadding || padding > maximumPadding) {
        return std::nullopt;
    }
    std::array<std::string, 2> names;
    for (std::size_t index = 0; index < names.size(); ++index) {
        if (!bones[index].is_string()) {
            return std::nullopt;
        }
        const auto& name = bones[index].get_ref<const std::string&>();
        if (name.empty() || name.size() > boneNameLimit || name.find_first_not_of(' ') == std::string::npos ||
            std::any_of(name.begin(), name.end(), [](unsigned char byte) { return byte < 0x20 || byte == 0x7F; })) {
            return std::nullopt;
        }
        names[index] = name;
    }
    if (names[0] == names[1]) {
        return std::nullopt;
    }
    return RegionRequest{std::move(names), padding};
}

Json Vector(const RE::NiPoint3& point)
{
    return Json::array({point.x, point.y, point.z});
}

Json Transform(const RE::NiTransform& transform)
{
    auto rotation = Json::array();
    for (const auto& row : transform.rotate.entry) {
        for (const float component : row) {
            rotation.push_back(component);
        }
    }
    return {{"translation", Vector(transform.translate)}, {"rotationRowMajor", rotation}, {"scale", transform.scale}};
}

Json Frustum(const RE::NiFrustum& frustum)
{
    return {
        {"left", frustum.fLeft}, {"right", frustum.fRight}, {"top", frustum.fTop}, {"bottom", frustum.fBottom},
        {"near", frustum.fNear}, {"far", frustum.fFar}, {"orthographic", frustum.bOrtho}
    };
}

bool FiniteFloats(const Json& value)
{
    if (value.is_number_float()) {
        return std::isfinite(value.get<double>());
    }
    if (value.is_array() || value.is_object()) {
        for (const auto& child : value) {
            if (!FiniteFloats(child)) {
                return false;
            }
        }
    }
    return true;
}

const RE::NiCamera* FindPrimaryCamera(RE::NiAVObject& root)
{
    std::array<RE::NiAVObject*, cameraTreeLimit> discovered{&root};
    std::size_t size = 1;
    const RE::NiCamera* result = nullptr;
    for (std::size_t index = 0; index < size; ++index) {
        auto* current = discovered[index];
        if (auto* camera = netimmerse_cast<RE::NiCamera*>(current)) {
            if (result) {
                return nullptr;
            }
            result = camera;
        }
        if (auto* node = current->AsNode()) {
            const auto& children = node->GetChildren();
            if (children.size() > cameraTreeLimit) {
                return nullptr;
            }
            for (const auto& child : children) {
                const auto end = discovered.begin() + size;
                if (!child || std::find(discovered.begin(), end, child.get()) != end) {
                    continue;
                }
                if (size == cameraTreeLimit) {
                    return nullptr;
                }
                discovered[size++] = child.get();
            }
        }
    }
    return result;
}

bool FinitePoint(const RE::NiPoint3& point)
{
    return std::isfinite(point.x) && std::isfinite(point.y) && std::isfinite(point.z);
}

Json ProjectPoint(const RE::NiPoint3& point, auto&& project)
{
    float x = 0, y = 0, depth = 0;
    const bool valid = project(point, x, y, depth);
    return {{"projected", valid}, {"uvDepth", Json::array({x, y, depth})}};
}

Json ProjectCorners(const RE::NiPoint3& lower, const RE::NiPoint3& upper, auto&& project)
{
    if (!FinitePoint(lower) || !FinitePoint(upper)) {
        return nullptr;
    }
    auto projected = Json::array();
    for (unsigned int corner = 0; corner < 8; ++corner) {
        const RE::NiPoint3 point{
            (corner & 1) ? upper.x : lower.x,
            (corner & 2) ? upper.y : lower.y,
            (corner & 4) ? upper.z : lower.z
        };
        projected.push_back(ProjectPoint(point, project));
    }
    return projected;
}

Json ProjectCorners(const RE::NiBound& bound, auto&& project)
{
    return ProjectCorners(
        {bound.center.x - bound.radius, bound.center.y - bound.radius, bound.center.z - bound.radius},
        {bound.center.x + bound.radius, bound.center.y + bound.radius, bound.center.z + bound.radius}, project);
}

Json ProjectRegion(const RegionRequest& region, const std::array<RE::NiPoint3, 2>& anchors, auto&& project)
{
    const auto& [first, second] = anchors;
    if (!FinitePoint(first) || !FinitePoint(second) ||
        std::hypot(static_cast<double>(first.x) - second.x, static_cast<double>(first.y) - second.y,
                   static_cast<double>(first.z) - second.z) <= 1e-4) {
        return nullptr;
    }
    const auto padding = static_cast<float>(region.padding);
    const RE::NiPoint3 lower{
        (std::min)(first.x, second.x) - padding,
        (std::min)(first.y, second.y) - padding,
        (std::min)(first.z, second.z) - padding
    };
    const RE::NiPoint3 upper{
        (std::max)(first.x, second.x) + padding,
        (std::max)(first.y, second.y) + padding,
        (std::max)(first.z, second.z) + padding
    };
    if (lower.x >= upper.x || lower.y >= upper.y || lower.z >= upper.z) {
        return nullptr;
    }
    auto corners = ProjectCorners(lower, upper, project);
    if (corners.is_null()) {
        return nullptr;
    }
    auto bones = Json::array();
    for (std::size_t index = 0; index < anchors.size(); ++index) {
        bones.push_back({
            {"name", region.bones[index]}, {"position", Vector(anchors[index])},
            {"projected", ProjectPoint(anchors[index], project)}
        });
    }
    Json result = {
        {"bones", std::move(bones)}, {"corners", std::move(corners)}, {"paddingGameUnits", region.padding}
    };
    if (!FiniteFloats(result)) {
        return nullptr;
    }
    return result;
}

Json ProjectActorRegion(RE::NiAVObject& root, const RegionRequest& region, auto&& project)
{
    std::array<RE::NiPoint3, 2> anchors{};
    for (std::size_t index = 0; index < region.bones.size(); ++index) {
        const auto& name = region.bones[index];
        const auto* node = root.GetObjectByName(RE::BSFixedString(name));
        if (!node || std::string_view(node->name) != std::string_view(name)) {
            return nullptr;
        }
        anchors[index] = node->world.translate;
    }
    return ProjectRegion(region, anchors, project);
}

Json CameraProjection(const RE::NiCamera& camera, const RE::NiBound& bound, RE::NiAVObject& actorRoot,
                      const std::optional<RegionRequest>& region, Json& regionReply)
{
    // Flat runtimes have a single projection matrix and a companion common viewport.
    // Copies here give the serialized and projected values the same task snapshot.
    const auto matrixData = camera.GetRuntimeData();
    const auto viewportData = camera.GetRuntimeData2();
    auto matrix = Json::array();
    for (const auto& row : matrixData.worldToCam) {
        for (const float value : row) {
            matrix.push_back(value);
        }
    }
    const auto viewport = std::bit_cast<std::array<float, 4>>(viewportData.port);
    Json result = {
        {"world", Transform(camera.world)}, {"worldToCam", matrix}, {"frustum", Frustum(viewportData.viewFrustum)},
        {"eyeFrustums", Json::array()}, {"viewport", viewport}
    };
    if (!FiniteFloats(result) || viewportData.port.GetWidth() <= 0 || viewportData.port.GetHeight() <= 0) {
        return nullptr;
    }
    const auto project = [&](const RE::NiPoint3& point, float& x, float& y, float& depth) {
        return RE::NiCamera::WorldPtToScreenPt3(matrixData.worldToCam, viewportData.port, point, x, y, depth, 1e-5f);
    };
    auto corners = ProjectCorners(bound, project);
    if (corners.is_null()) {
        return nullptr;
    }
    result["projectedBoundCorners"] = std::move(corners);
    if (region) {
        regionReply = ProjectActorRegion(actorRoot, *region, project);
    }
    return result;
}

Json Observe(const SnapshotRequest& request)
{
    const auto world = worldState.load();
    if (!taskThread.IsCurrent()) {
        return Failure(world, "wrong_task_thread");
    }
    if (Clock::now() >= request.deadline) {
        return Failure(world, "snapshot_deadline_elapsed");
    }
    if (world != request.world || (world & worldActive) == 0) {
        return Failure(world, "world_changed_before_snapshot");
    }

    auto* actor = RE::TESForm::LookupByID<RE::Actor>(request.actor);
    auto* root = actor && actor->GetParentCell() ? (request.region ? actor->Get3D(false) : actor->Get3D()) : nullptr;
    if (!root || actor->GetFormID() != request.actor || !actor->GetCharController()) {
        return Failure(world, "loaded_actor_or_controller_unavailable");
    }
    const auto handle = actor->GetHandle().native_handle();
    if (handle == 0) {
        return Failure(world, "actor_handle_unavailable");
    }
    auto* playerCamera = RE::PlayerCamera::GetSingleton();
    auto* ui = RE::UI::GetSingleton();
    auto* main = RE::Main::GetSingleton();
    if (!playerCamera || !playerCamera->cameraRoot || !ui || !main) {
        return Failure(world, "game_camera_or_ui_unavailable");
    }
    const auto* camera = FindPrimaryCamera(*playerCamera->cameraRoot);
    if (!camera) {
        return Failure(world, "unique_flat_primary_camera_unavailable");
    }
    const auto bound = root->worldBound;
    if (!(std::isfinite(bound.radius) && bound.radius > 0 &&
          std::isfinite(bound.center.x) && std::isfinite(bound.center.y) && std::isfinite(bound.center.z))) {
        return Failure(world, "positive_finite_actor_bound_unavailable");
    }

    RE::CFilter filter{};
    actor->GetCollisionFilterInfo(filter);
    auto reply = Envelope(world);
    if (reply.at("ok") != true) {
        return Failure(world, "process_identity_unavailable");
    }
    reply["atomicRenderSnapshot"] = false;
    reply["projectionSource"] = projectionSource;
    reply["phase"] = "skse_main_thread_task";
    reply["freezeTime"] = main->GetRuntimeData().freezeTime;
    reply["ui"] = {
        {"menusVisible", ui->IsShowingMenus()}, {"paused", ui->GameIsPaused()},
        {"blockingMenu", ui->IsModalMenuOpen() || ui->IsItemMenuOpen() || ui->IsApplicationMenuOpen()}
    };
    reply["actor"] = {
        {"reference", std::format("0x{:08X}", request.actor)}, {"runtimeHandle", handle},
        {"restrained", actor->AsActorState()->GetLifeState() == RE::ACTOR_LIFE_STATE::kRestrained},
        {"aiEnabled", actor->IsAIEnabled()}, {"collisionsEnabled", !filter.QNoCollision()},
        {"collisionFilter", filter.filter}, {"collisionBasis", "native actor CFilter no-collision flag"},
        {"position", Vector(actor->GetPosition())}, {"angles", Vector(actor->GetAngle())},
        {"bound", {{"center", Vector(bound.center)}, {"radius", bound.radius}}}
    };
    reply["cameraRoot"] = Transform(playerCamera->cameraRoot->world);
    Json regionReply;
    reply["camera"] = CameraProjection(*camera, bound, *root, request.region, regionReply);
    if (reply["camera"].is_null() || !FiniteFloats(reply)) {
        return Failure(world, "projection_or_actor_state_invalid");
    }
    if (request.region) {
        if (regionReply.is_null()) {
            return Failure(world, "region_projection_unavailable");
        }
        reply["regionProjection"] = std::move(regionReply);
    }

    const auto observed = Clock::now();
    reply["available"] = true;
    reply["sample"] = {
        {"lifecycleEpoch", world >> 1}, {"sequence", ++sequence},
        {"producerMonotonicNs", std::chrono::duration_cast<std::chrono::nanoseconds>(
            observed.time_since_epoch()).count()},
        {"clock", "steady_clock"}, {"phase", "skse_main_thread_task"}, {"requestNonce", request.nonce}
    };
    return reply;
}

Json Snapshot(std::uint64_t world, std::chrono::milliseconds timeout, std::uint32_t actor, std::string nonce,
              std::optional<RegionRequest> region)
{
    if ((world & worldActive) == 0) {
        return Failure(world, "world_unavailable");
    }
    if (!tasks) {
        return Failure(world, "skse_tasks_unavailable");
    }
    if (!taskThread.Ready()) {
        return Failure(world, "task_thread_unavailable");
    }
    if (taskThread.IsCurrent()) {
        return Failure(world, "listener_on_game_thread");
    }

    auto request = std::make_shared<SnapshotRequest>(SnapshotRequest{
        {}, world, Clock::now() + timeout, actor, std::move(nonce), std::move(region)
    });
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
    if (future.wait_until(request->deadline) != std::future_status::ready || Clock::now() >= request->deadline) {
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
    const auto length = args ? strnlen_s(args, requestLimit + 1) : 0;
    if (length == 0 || length > requestLimit) {
        return Failure(world, "invalid_request_length");
    }
    const auto input = Json::parse(std::string_view(args, length), nullptr, false);
    if (!input.is_object() || !input.contains("kind") || input.at("kind") != provider ||
        !input.contains("action") || !input.at("action").is_string()) {
        return Failure(world, "invalid_request");
    }
    for (const auto& field : input.items()) {
        const auto& key = field.key();
        if (key != "kind" && key != "action" && key != "timeoutMs" && key != "requestNonce" &&
            key != "actor" && key != "region") {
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
    const auto action = input.at("action").get_ref<const std::string&>();
    if (action == "capabilities") {
        if (input.contains("actor") || input.contains("requestNonce") || input.contains("region")) {
            return Failure(world, "invalid_capabilities_request");
        }
        if ((world & worldActive) == 0) {
            return Failure(world, "world_unavailable");
        }
        if (!taskThread.Ready()) {
            return Failure(world, "task_thread_unavailable");
        }
        auto reply = Envelope(world);
        reply["actions"] = Json::array({"capabilities", "snapshot"});
        reply["projectionSource"] = projectionSource;
        reply["regionProjection"] = regionProjection;
        reply["phase"] = "skse_main_thread_task";
        return reply;
    }
    const auto nonce = input.value("requestNonce", Json());
    if (action != "snapshot" || !nonce.is_string() || !IsNonce(nonce.get_ref<const std::string&>())) {
        return Failure(world, "invalid_snapshot_request");
    }
    const auto actor = input.contains("actor") ? ParseActor(input.at("actor")) : playerFormId;
    if (actor == 0) {
        return Failure(world, "invalid_actor_form_id");
    }
    std::optional<RegionRequest> region;
    if (input.contains("region")) {
        region = ParseRegion(input.at("region"));
        if (!region) {
            return Failure(world, "invalid_region_request");
        }
    }
    return Snapshot(world, std::chrono::milliseconds(timeoutMs), actor, nonce.get<std::string>(), std::move(region));
}

void Handle(void*, const char* args, void* sink, DevBenchAPI::WriteFn write)
{
    std::string payload;
    try {
        payload = HandleRequest(args).dump();
    } catch (...) {
        // All argument and sink storage remains with the host.
        write(sink, R"({"ok":false,"available":false,"error":"se_photography_provider_exception"})");
        return;
    }
    write(sink, payload.c_str());
}

void TransitionWorld(bool active)
{
    // Lifecycle notifications carry the epoch; they do not identify the task thread.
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
                taskThread.Begin(tasks);
                auto* host = DevBenchAPI::GetDevBenchInterface001();
                if (host && host->GetBuildNumber() >= 10500) {
                    registered = true;
                    if (!host->RegisterToolExtension("inspect", provider, descriptor, Handle, nullptr)) {
                        OutputDebugStringA("AutotestSEPhotographyObserver: duplicate inspect registration.\n");
                    }
                }
            } catch (...) {
                OutputDebugStringA("AutotestSEPhotographyObserver: inspect registration failed.\n");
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

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 1, 0, 0},
    .Name = "AutotestSEPhotographyObserver",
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
    if (!SupportsRuntime(load) || REL::Module::IsVR() || REL::Module::get().version() != supportedRuntime) {
        return false;
    }
    SKSE::Init(load);
    tasks = SKSE::GetTaskInterface();
    const auto* messaging = SKSE::GetMessagingInterface();
    return tasks && messaging && messaging->RegisterListener(OnMessage);
}
