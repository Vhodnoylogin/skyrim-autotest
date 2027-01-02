// Link with the pinned SDK and DevBench API. This harness mocks the SKSE task queue
// and tests the projection inputs separately. It never calls an engine function.
#include "SEPhotographyObserver.cpp"

#include <iostream>
#include <limits>
#include <stdexcept>

namespace {
using Message = SKSE::MessagingInterface;
using Delegate = SKSE::Impl::TaskDelegate;
using namespace std::chrono_literals;

std::promise<Delegate*> queuedTask;
unsigned int checks = 0;

constexpr auto capabilities = R"({"kind":"autotest_se_photography","action":"capabilities"})";
constexpr auto snapshot = R"({"kind":"autotest_se_photography","action":"snapshot","actor":"0xFF012345","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":100})";

void Queue(void* task)
{
    queuedTask.set_value(static_cast<Delegate*>(task));
}

void Require(bool value, const char* reason)
{
    if (!value) {
        throw std::runtime_error(reason);
    }
    ++checks;
}

void OnEvent(std::uint32_t event, bool success = false)
{
    Message::Message message{"SKSE", event, 0, success ? reinterpret_cast<void*>(1) : nullptr};
    OnMessage(&message);
}

struct Output {
    int writes = 0;
    Json result;
};

void Capture(void* sink, const char* json)
{
    auto* output = static_cast<Output*>(sink);
    ++output->writes;
    output->result = Json::parse(json);
}

void CheckExactRuntime()
{
    SKSE::Impl::SKSEInterface abi{};
    const auto* query = reinterpret_cast<const SKSE::QueryInterface*>(&abi);
    SKSE::PluginInfo info{};
    abi.runtimeVersion = SKSE::RUNTIME_SSE_1_7_104.pack();
    Require(SKSEPlugin_Query(query, &info) && std::string_view(info.name) == "AutotestSEPhotographyObserver",
            "exact flat runtime");
    abi.runtimeVersion = SKSE::RUNTIME_VR_1_4_15.pack();
    Require(!SKSEPlugin_Query(query, &info), "VR runtime excluded");
    abi.runtimeVersion = REL::Version{1, 6, 1170, 0}.pack();
    Require(!SKSEPlugin_Query(query, &info), "other flat runtime excluded");
    abi.runtimeVersion = SKSE::RUNTIME_SSE_1_7_104.pack();
    abi.isEditor = 1;
    Require(!SKSEPlugin_Query(query, &info), "editor excluded");
}

void CheckProjectionInputs()
{
    const auto project = [](const RE::NiPoint3& point, float& x, float& y, float& depth) {
        x = point.x;
        y = point.y;
        depth = point.z;
        return depth > 15;
    };
    const auto data = ProjectCorners(RE::NiBound{{5, 10, 15}, 2}, project);
    Require(data.size() == 8, "all cube corners sampled");
    std::size_t index = 0;
    for (const float z : {13.f, 17.f}) {
        for (const float y : {8.f, 12.f}) {
            for (const float x : {3.f, 7.f}) {
                const auto& corner = data.at(index++);
                Require(corner.at("uvDepth") == Json::array({x, y, z}) && corner.at("projected") == (z == 17),
                        "corner position and native projection status");
            }
        }
    }
    const auto highest = (std::numeric_limits<float>::max)();
    Require(ProjectCorners(RE::NiBound{{highest, 0, 0}, highest}, project).is_null(),
            "non-finite derived corner refused");
    Require(!FiniteFloats(Json::array({0.0, std::numeric_limits<double>::quiet_NaN()})),
            "non-finite native observation refused");
}

Json BoneSegmentRequest()
{
    return {{"bones", Json::array({"Fixture Knee [Knee]", "Fixture Ankle [Ankl]"})}, {"paddingGameUnits", 2.5}};
}

void CheckRegionProjection()
{
    const auto wire = BoneSegmentRequest();
    const auto request = ParseRegion(wire);
    Require(request.has_value(), "valid two-anchor region");
    const std::array<RE::NiPoint3, 2> anchors{{{10, 20, 30}, {4, 12, 22}}};
    const auto project = [](const RE::NiPoint3& point, float& u, float& v, float& depth) {
        u = point.x;
        v = point.y;
        depth = point.z;
        return depth > 26.f;
    };
    const auto region = ProjectRegion(*request, anchors, project);
    Require(region.at("paddingGameUnits") == 2.5 && region.at("bones").size() == 2,
            "region reports the requested padding and two actual anchors");
    for (std::size_t i = 0; i < anchors.size(); ++i) {
        const auto& bone = region.at("bones").at(i);
        const auto& anchor = anchors[i];
        Require(bone.at("name") == wire.at("bones").at(i) &&
                bone.at("position") == Json::array({anchor.x, anchor.y, anchor.z}) &&
                bone.at("projected").at("uvDepth") == bone.at("position") &&
                bone.at("projected").at("projected") == (anchor.z > 26.f),
                "anchor identity, position and projection remain in request order");
    }
    const auto& corners = region.at("corners");
    Require(corners.size() == 8, "region samples every padded bound corner");
    std::size_t index = 0;
    for (float z : {19.5f, 32.5f}) {
        for (float y : {9.5f, 22.5f}) {
            for (float x : {1.5f, 12.5f}) {
                const auto& corner = corners.at(index++);
                Require(corner.at("uvDepth") == Json::array({x, y, z}) && corner.at("projected") == (z > 26.f),
                        "padded regional bound preserves each native projection and front/behind flag");
            }
        }
    }
    auto invalid = anchors;
    invalid[1] = invalid[0];
    Require(ProjectRegion(*request, invalid, project).is_null(), "coincident anchors refused");
    invalid[1].x = std::numeric_limits<float>::quiet_NaN();
    Require(ProjectRegion(*request, invalid, project).is_null(), "non-finite region anchor refused");
}

void CheckRequestsAndLifecycle()
{
    Output output;
    Handle(nullptr, capabilities, &output, Capture);
    Require(output.writes == 1 && output.result["error"] == "world_unavailable", "inactive capabilities");
    OnEvent(Message::kNewGame);
    static const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
    tasks = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
    auto queued = queuedTask.get_future();
    auto registrar = std::async(std::launch::async, [] { OnEvent(Message::kDataLoaded); });
    registrar.get();
    Require(queued.wait_for(2s) == std::future_status::ready, "registration queues a separate affinity witness");
    Require(HandleRequest(capabilities)["error"] == "task_thread_unavailable", "capabilities wait for witnessed task thread");
    Require(HandleRequest(snapshot)["error"] == "task_thread_unavailable", "snapshot does not wait before task witness");
    auto* witness = queued.get();
    witness->Run();
    witness->Dispose();
    queuedTask = std::promise<Delegate*>{};
    const auto active = HandleRequest(capabilities);
    Require(active["ok"] == true && active["readOnly"] == true && active["lifecycleEpoch"] == 1 &&
            active["schemaVersion"] == 2 && active["contract"] == contract && active["protocol"] == protocol &&
            active["edition"] == "se" && active["runtimeVersion"] == "1.7.104.0" &&
            active["providerVersion"] == "1.1.0" && active["regionProjection"] == "bone-segment-aabb/1" &&
            active["projectionSource"] == projectionSource &&
            active["process"]["pid"] == GetCurrentProcessId() &&
            active["process"]["createdFileTime100ns"].get<std::uint64_t>() > 0, "active typed capability");
    Require(HandleRequest(R"({"kind":"autotest_se_photography","action":"capabilities","actor":"0x14"})")["error"] ==
            "invalid_capabilities_request", "no actor in capability probe");
    Require(HandleRequest(R"({"kind":"autotest_se_photography","action":"snapshot","actor":"0x14"})")["error"] ==
            "invalid_snapshot_request", "snapshot requires its nonce");
    Require(HandleRequest(R"({"kind":"autotest_se_photography","action":"snapshot","actor":"0x0","requestNonce":"0123456789abcdef0123456789abcdef"})")["error"] ==
            "invalid_actor_form_id", "zero actor rejected");
    Require(HandleRequest(R"({"kind":"autotest_se_photography","action":"capabilities","timeoutMs":-100})")["error"] ==
            "invalid_timeout", "negative deadline rejected");
    Require(HandleRequest(R"({"kind":"autotest_se_photography","action":"capabilities","timeoutMs":18446744073709551615})")["error"] ==
            "invalid_timeout", "unsigned overflow deadline rejected");
    const std::string tooLarge(requestLimit + 1, ' ');
    Require(HandleRequest(tooLarge.c_str())["error"] == "invalid_request_length", "request byte limit");
    Require(ParseActor("0xFF012345") == 0xFF012345 && ParseActor("0x14") == playerFormId, "exact actor FormIDs");
    Require(ParseActor("0X14") == 0 && ParseActor("0x100000000") == 0 && ParseActor("0x14x") == 0,
            "no malformed FormIDs");
    OnEvent(Message::kPreLoadGame);
    Require(HandleRequest(capabilities)["error"] == "world_unavailable", "preload invalidates epoch");
    OnEvent(Message::kPostLoadGame);
    Require(HandleRequest(capabilities)["error"] == "world_unavailable", "failed load stays inactive");
    OnEvent(Message::kPostLoadGame, true);
    Require(HandleRequest(capabilities)["lifecycleEpoch"] == 4, "successful load starts fresh epoch");
}

void CheckRegionRequests()
{
    const auto schema = Json::parse(descriptor).at("inputSchema").at("properties").at("region");
    Require(schema.at("type") == "object" && schema.at("additionalProperties") == false &&
            schema.at("required") == Json::array({"bones", "paddingGameUnits"}) &&
            schema.at("properties").at("bones").at("minItems") == 2 &&
            schema.at("properties").at("bones").at("maxItems") == 2 &&
            schema.at("properties").at("paddingGameUnits").at("minimum") == 0.25 &&
            schema.at("properties").at("paddingGameUnits").at("maximum") == 128.0,
            "registered schema declares the exact bounded two-anchor request");

    // Correct requests reach the existing thread gate. None may invoke the engine.
    auto request = Json::parse(snapshot);
    request["region"] = BoneSegmentRequest();
    Require(HandleRequest(snapshot)["error"] == "listener_on_game_thread", "legacy whole-body snapshot remains valid");
    for (double padding : {0.25, 128.0}) {
        request["region"]["paddingGameUnits"] = padding;
        Require(HandleRequest(request.dump().c_str())["error"] == "listener_on_game_thread",
                "region request accepts both padding bounds");
    }
    for (const auto& bones : {Json::array({"First"}), Json::array({"First", "First"}),
                             Json::array({"First", "Second", "Third"}), Json::array({"", "Second"}),
                             Json::array({std::string(129, 'X'), "Second"})}) {
        request["region"] = BoneSegmentRequest();
        request["region"]["bones"] = bones;
        Require(HandleRequest(request.dump().c_str())["error"] == "invalid_region_request",
                "invalid anchor list refused before any task is queued");
    }
    for (const auto& padding : {Json(0.249), Json(128.001), Json(false), Json()}) {
        request["region"] = BoneSegmentRequest();
        request["region"]["paddingGameUnits"] = padding;
        Require(HandleRequest(request.dump().c_str())["error"] == "invalid_region_request",
                "out-of-bounds or nonnumeric padding refused");
    }
    request["region"] = BoneSegmentRequest();
    request["region"]["unexpected"] = 1;
    Require(HandleRequest(request.dump().c_str())["error"] == "invalid_region_request", "region request is closed");
    auto cap = Json::parse(capabilities);
    cap["region"] = BoneSegmentRequest();
    Require(HandleRequest(cap.dump().c_str())["error"] == "invalid_capabilities_request",
            "capability request cannot include actor geometry");
}

void CheckTaskQueue()
{
    Require(HandleRequest(snapshot)["error"] == "listener_on_game_thread", "reject game-thread block");
    auto queued = queuedTask.get_future();
    auto worker = std::async(std::launch::async, [] { return HandleRequest(snapshot); });
    Require(queued.wait_for(2s) == std::future_status::ready, "listener queued task");
    auto* task = queued.get();
    Require(worker.get()["error"] == "snapshot_deadline_elapsed", "listener wait bounded");
    auto retry = std::async(std::launch::async, [] { return HandleRequest(snapshot); });
    Require(retry.get()["error"] == "snapshot_already_pending", "expired task retains its queue slot");
    task->Run(); // Expired before any engine call.
    task->Dispose();
    Require(pendingRead.expired(), "queued task released heap request");

    const auto previousWorld = worldState.load();
    OnEvent(Message::kPreLoadGame);
    const SnapshotRequest oldRequest{{}, previousWorld, Clock::now() + 2s, playerFormId,
                                     "0123456789abcdef0123456789abcdef", std::nullopt};
    Require(Observe(oldRequest)["error"] == "world_changed_before_snapshot", "old task rejects new epoch");
    auto wrongThread = std::async(std::launch::async, [&] { return Observe(oldRequest); });
    Require(wrongThread.get()["error"] == "wrong_task_thread", "queue drift refuses before camera access");
}
}

int main()
{
    try {
        CheckExactRuntime();
        CheckProjectionInputs();
        CheckRegionProjection();
        CheckRequestsAndLifecycle();
        CheckRegionRequests();
        CheckTaskQueue();
        std::cout << "Passed " << checks << " native SE photography observer checks without game launch.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
