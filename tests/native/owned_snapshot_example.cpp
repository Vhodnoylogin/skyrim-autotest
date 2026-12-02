// Link with the pinned SDK and API companion. The harness never invokes the
// SKSE load export or calls an engine function. Only the task queue is stubbed.
#include "OwnedSnapshotExample.cpp"

#include <condition_variable>
#include <functional>
#include <iostream>
#include <thread>
#include <stdexcept>

namespace {
using Message = SKSE::MessagingInterface;
using Delegate = SKSE::Impl::TaskDelegate;
using ExampleProvider = autotest::observation::Provider<ExamplePlayer>;
using namespace std::chrono_literals;
std::promise<Delegate*> queuedTask;
std::function<void(Delegate*)> earlyDispatch;

constexpr auto capabilities = R"({"kind":"autotest_example_player","action":"capabilities"})";
constexpr auto snapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":100})";
constexpr auto longerSnapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":2000})";

void Queue(void* task) { queuedTask.set_value(static_cast<Delegate*>(task)); }
void QueueEarly(void* task) { earlyDispatch(static_cast<Delegate*>(task)); }

void Run(Delegate* task)
{
    task->Run();
    task->Dispose();
}

void QueueInline(void* task) { Run(static_cast<Delegate*>(task)); }

std::future<Delegate*> NextTask()
{
    queuedTask = std::promise<Delegate*>();
    return queuedTask.get_future();
}

void Require(bool value, const char* reason)
{
    if (!value) {
        throw std::runtime_error(reason);
    }
}

void OnEvent(auto& reader, std::uint32_t event, bool success = false)
{
    Message::Message message{"SKSE", event, 0, success ? reinterpret_cast<void*>(1) : nullptr};
    reader.OnMessage(&message);
}

struct SyntheticPlayer : ExamplePlayer {
    static inline unsigned sampleCount = 0;

    static const char* Sample(Json& reply)
    {
        ++sampleCount;
        reply["synthetic"] = true;
        reply["threadId"] = GetCurrentThreadId();
        return nullptr;
    }
};

void TestDispatchBoundaries()
{
    const SKSE::Impl::SKSETaskInterface inlineProxy{SKSE::TaskInterface::kVersion, QueueInline, nullptr};
    ExampleProvider inlineReader(reinterpret_cast<const SKSE::TaskInterface*>(&inlineProxy));
    OnEvent(inlineReader, Message::kDataLoaded);
    OnEvent(inlineReader, Message::kNewGame);
    Require(inlineReader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
            "inline AddTask on the registering thread cannot prove affinity");
    Require(inlineReader.HandleRequest(snapshot)["error"] == "task_thread_unavailable",
            "an inline registration callback cannot admit a read");

    std::promise<DWORD> dispatched;
    auto proof = dispatched.get_future();
    std::mutex mutex;
    std::condition_variable_any waitForStop;
    std::jthread game;
    earlyDispatch = [&](Delegate* task) {
        game = std::jthread([&, task](std::stop_token stop) {
            Run(task);
            dispatched.set_value(GetCurrentThreadId());
            std::unique_lock lock(mutex);
            waitForStop.wait(lock, stop, [] { return false; });
        });
        Require(proof.wait_for(2s) == std::future_status::ready, "different-thread probe ran during enqueue");
    };
    const SKSE::Impl::SKSETaskInterface earlyProxy{SKSE::TaskInterface::kVersion, QueueEarly, nullptr};
    ExampleProvider earlyReader(reinterpret_cast<const SKSE::TaskInterface*>(&earlyProxy));
    OnEvent(earlyReader, Message::kDataLoaded);
    OnEvent(earlyReader, Message::kNewGame);
    Require(proof.get() != GetCurrentThreadId(), "enqueue overlaps a real distinct dispatcher thread");
    Require(earlyReader.HandleRequest(capabilities)["ok"] == true, "different-thread early callback proves affinity");
    game.request_stop();
    game.join();
    Require(earlyReader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
            "a stopped dispatcher invalidates its retained thread identity");
    earlyDispatch = {};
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
        const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
        auto* queue = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
        TestDispatchBoundaries();
        ExampleProvider reader(queue);
        auto queued = NextTask();
        OnEvent(reader, Message::kDataLoaded);
        Output output;
        ExampleProvider::Handle(&reader, capabilities, &output, Capture);
        Require(output.writes == 1 && output.result["error"] == "world_unavailable", "inactive capabilities");
        OnEvent(reader, Message::kNewGame);
        Require(reader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
                "capabilities withheld until the queue probe executes");
        Require(reader.HandleRequest(snapshot)["error"] == "task_thread_unavailable",
                "an unproven listener cannot queue a snapshot or claim the dispatcher");
        Require(queued.wait_for(2s) == std::future_status::ready, "one startup affinity probe was queued");
        Run(queued.get()); // Valid deferred callback on the original kDataLoaded thread.
        const auto first = reader.HandleRequest(capabilities);
        Require(first["schemaVersion"] == 2 && first["contract"] == "owned-snapshot-v2" &&
                first["lifecycleEpoch"] == 1 && first["ok"] == true && first["readOnly"] == true &&
                first["process"]["pid"] == GetCurrentProcessId() &&
                first["process"]["createdFileTime100ns"].get<std::uint64_t>() > 0, "active capabilities and identity");
        Require(reader.HandleRequest(R"({"kind":"autotest_example_player","action":"snapshot"})")["error"] ==
                "invalid_snapshot_request", "missing nonce");
        Require(reader.HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","extra":1})")["error"] ==
                "invalid_request_key", "closed request");
        Require(reader.HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":-100})")["error"] ==
                "invalid_timeout", "negative timeout");
        Require(reader.HandleRequest(R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":18446744073709551615})")["error"] ==
                "invalid_timeout", "unsigned overflow timeout");
        OnEvent(reader, Message::kPreLoadGame);
        Require(reader.HandleRequest(capabilities)["error"] == "world_unavailable", "preload invalidates epoch");
        OnEvent(reader, Message::kPostLoadGame);
        Require(reader.HandleRequest(capabilities)["error"] == "world_unavailable", "failed load stays inactive");
        OnEvent(reader, Message::kPostLoadGame, true);
        Require(reader.HandleRequest(capabilities)["lifecycleEpoch"] == 4, "successful load starts fresh epoch");

        Require(reader.HandleRequest(snapshot)["error"] == "listener_on_game_thread", "reject game-thread block");
        queued = NextTask();
        auto worker = std::async(std::launch::async, [&] { return reader.HandleRequest(snapshot); });
        Require(queued.wait_for(2s) == std::future_status::ready, "listener queued task");
        auto* task = queued.get();
        Require(worker.get()["error"] == "snapshot_deadline_elapsed", "listener wait was bounded");
        auto retry = std::async(std::launch::async, [&] { return reader.HandleRequest(snapshot); });
        Require(retry.get()["error"] == "snapshot_already_pending", "timed-out task keeps its owned slot");
        Run(task); // Expired before any engine call.

        queued = NextTask();
        worker = std::async(std::launch::async, [&] { return reader.HandleRequest(longerSnapshot); });
        Require(queued.wait_for(2s) == std::future_status::ready, "slot released after disposing the expired task");
        task = queued.get();
        OnEvent(reader, Message::kPreLoadGame);
        Run(task); // Crossed the lifecycle fence before any engine read.
        Require(worker.get()["error"] == "world_changed_after_snapshot", "old task cannot supply a snapshot in the new epoch");

        autotest::observation::Provider<SyntheticPlayer> synthetic(queue);
        queued = NextTask();
        auto registration = std::async(std::launch::async, [&] {
            OnEvent(synthetic, Message::kDataLoaded);
            return GetCurrentThreadId();
        });
        Require(registration.get() != GetCurrentThreadId(), "native registration is on a different thread");
        Require(queued.wait_for(2s) == std::future_status::ready, "registration queued the affinity probe");
        Run(queued.get()); // The actual SKSE task callback runs on this test's game thread.
        OnEvent(synthetic, Message::kNewGame);
        Require(synthetic.HandleRequest(capabilities)["ok"] == true, "registration thread mismatch does not block admission");
        queued = NextTask();
        worker = std::async(std::launch::async, [&] { return synthetic.HandleRequest(longerSnapshot); });
        Require(queued.wait_for(2s) == std::future_status::ready, "read-only synthetic task queued");
        task = queued.get();
        Run(task);
        const auto captured = worker.get();
        const auto& sample = captured["sample"];
        Require(captured["available"] == true && captured["synthetic"] == true && sample["sequence"] == 1 &&
                sample["lifecycleEpoch"] == 1 && sample["producerMonotonicNs"].get<std::uint64_t>() > 0 &&
                sample["phase"] == "skse_main_thread_task" && sample["requestNonce"] == "0123456789abcdef0123456789abcdef" &&
                captured["threadId"] == GetCurrentThreadId(), "fresh sample is read on the proved dispatcher");

        queued = NextTask();
        worker = std::async(std::launch::async, [&] { return synthetic.HandleRequest(longerSnapshot); });
        Require(queued.wait_for(2s) == std::future_status::ready, "second snapshot queued");
        auto drifted = std::async(std::launch::async, Run, queued.get());
        drifted.get();
        Require(worker.get()["error"] == "wrong_task_thread" && SyntheticPlayer::sampleCount == 1,
                "a dispatch on another thread is denied without sampling or rebinding");
        std::cout << "Passed native parser, identity, lifecycle and task-queue checks with synthetic snapshots.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
