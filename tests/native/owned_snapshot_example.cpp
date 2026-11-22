// Link with the pinned SDK and API companion. The harness never invokes the
// SKSE load export or calls an engine function. Only the task queue is stubbed.
#include "OwnedSnapshotExample.cpp"

#include <iostream>
#include <stdexcept>

namespace {
using Message = SKSE::MessagingInterface;
using Delegate = SKSE::Impl::TaskDelegate;
std::promise<Delegate*> queuedTask;

constexpr auto capabilities = R"({"kind":"autotest_example_player","action":"capabilities"})";
constexpr auto snapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":100})";

void Queue(void* task) { queuedTask.set_value(static_cast<Delegate*>(task)); }

void Require(bool value, const char* reason)
{
    if (!value) {
        throw std::runtime_error(reason);
    }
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
}

int main()
{
    try {
        Output output;
        Handle(nullptr, capabilities, &output, Capture);
        Require(output.writes == 1 && output.result["error"] == "world_unavailable", "inactive capabilities");
        OnEvent(Message::kNewGame);
        const auto first = HandleRequest(capabilities);
        Require(first["schemaVersion"] == 2 && first["contract"] == "owned-snapshot-v2" &&
                first["lifecycleEpoch"] == 1 && first["ok"] == true && first["readOnly"] == true &&
                first["process"]["pid"] == GetCurrentProcessId() &&
                first["process"]["createdFileTime100ns"].get<std::uint64_t>() > 0, "active capabilities and identity");
        Require(HandleRequest(R"({"kind":"autotest_example_player","action":"snapshot"})")["error"] ==
                "invalid_snapshot_request", "missing nonce");
        Require(HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","extra":1})")["error"] ==
                "invalid_request_key", "closed request");
        Require(HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":-100})")["error"] ==
                "invalid_timeout", "negative timeout");
        Require(HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":18446744073709551615})")["error"] ==
                "invalid_timeout", "unsigned overflow timeout");
        OnEvent(Message::kPreLoadGame);
        Require(HandleRequest(capabilities)["error"] == "world_unavailable", "preload invalidates epoch");
        OnEvent(Message::kPostLoadGame);
        Require(HandleRequest(capabilities)["error"] == "world_unavailable", "failed load stays inactive");
        OnEvent(Message::kPostLoadGame, true);
        Require(HandleRequest(capabilities)["lifecycleEpoch"] == 4, "successful load starts fresh epoch");

        gameThread = GetCurrentThreadId();
        const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
        tasks = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
        Require(HandleRequest(snapshot)["error"] == "listener_on_game_thread", "reject game-thread block");
        auto queued = queuedTask.get_future();
        auto worker = std::async(std::launch::async, [] { return HandleRequest(snapshot); });
        Require(queued.wait_for(2s) == std::future_status::ready, "listener queued task");
        auto* task = queued.get();
        Require(worker.get()["error"] == "snapshot_deadline_elapsed", "listener wait was bounded");
        auto retry = std::async(std::launch::async, [] { return HandleRequest(snapshot); });
        Require(retry.get()["error"] == "snapshot_already_pending", "timed-out task keeps its owned slot");
        task->Run(); // Expired before any engine call.
        task->Dispose();
        Require(pendingRead.expired(), "queued task released its heap request");

        const auto previousWorld = worldState.load();
        OnEvent(Message::kPreLoadGame);
        const SnapshotRequest oldRequest{{}, previousWorld, Clock::now() + 2s, "0123456789abcdef0123456789abcdef"};
        Require(Observe(oldRequest)["error"] == "world_changed_before_snapshot", "old task rejects new epoch");
        std::cout << "Passed 15 native checks of the parser, identity, lifecycle, sink and bounded task queue.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
