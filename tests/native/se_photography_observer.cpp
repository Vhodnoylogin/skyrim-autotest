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
    abi.runtimeVersion = supportedRuntime.pack();
    Require(SKSEPlugin_Query(query, &info) && std::string_view(info.name) == "AutotestSEPhotographyObserver",
            "exact flat runtime");
    abi.runtimeVersion = SKSE::RUNTIME_VR_1_4_15.pack();
    Require(!SKSEPlugin_Query(query, &info), "VR runtime excluded");
    abi.runtimeVersion = REL::Version{1, 6, 1170, 0}.pack();
    Require(!SKSEPlugin_Query(query, &info), "other flat runtime excluded");
    abi.runtimeVersion = supportedRuntime.pack();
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

void CheckRequestsAndLifecycle()
{
    Output output;
    Handle(nullptr, capabilities, &output, Capture);
    Require(output.writes == 1 && output.result["error"] == "world_unavailable", "inactive capabilities");
    OnEvent(Message::kNewGame);
    const auto active = HandleRequest(capabilities);
    Require(active["ok"] == true && active["readOnly"] == true && active["lifecycleEpoch"] == 1 &&
            active["schemaVersion"] == 2 && active["contract"] == contract && active["protocol"] == protocol &&
            active["edition"] == "se" && active["runtimeVersion"] == "1.7.104.0" &&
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

void CheckTaskQueue()
{
    gameThread = GetCurrentThreadId();
    const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
    tasks = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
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
                                     "0123456789abcdef0123456789abcdef"};
    Require(Observe(oldRequest)["error"] == "world_changed_before_snapshot", "old task rejects new epoch");
}
}

int main()
{
    try {
        CheckExactRuntime();
        CheckProjectionInputs();
        CheckRequestsAndLifecycle();
        CheckTaskQueue();
        std::cout << "Passed " << checks << " native SE photography observer checks without game launch.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
