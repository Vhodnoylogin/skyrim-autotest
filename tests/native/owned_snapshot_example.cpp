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
using UIDelegate = SKSE::Impl::UIDelegate_v1;
using ExampleProvider = autotest::observation::Provider<ExamplePlayer>;
using namespace std::chrono_literals;
std::promise<Delegate*> queuedTask;
std::promise<UIDelegate*> queuedUITask;
std::function<void(Delegate*)> earlyDispatch;

constexpr auto capabilities = R"({"kind":"autotest_example_player","action":"capabilities"})";
constexpr auto snapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":100})";
constexpr auto longerSnapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":2000})";

void Queue(void* task) { queuedTask.set_value(static_cast<Delegate*>(task)); }
void QueueUI(void* task) { queuedUITask.set_value(static_cast<UIDelegate*>(task)); }
void QueueEarly(void* task) { earlyDispatch(static_cast<Delegate*>(task)); }

void Run(Delegate* task)
{
    task->Run();
    task->Dispose();
}

void RunUI(UIDelegate* task)
{
    task->Run();
    task->Dispose();
}

void QueueInline(void* task) { Run(static_cast<Delegate*>(task)); }

std::future<UIDelegate*> NextUITask()
{
    queuedUITask = std::promise<UIDelegate*>();
    return queuedUITask.get_future();
}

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
    static inline std::function<void()> beforeDescribe;

    static void Describe(Json&)
    {
        if (beforeDescribe) {
            beforeDescribe();
        }
    }

    static const char* Sample(Json& reply)
    {
        ++sampleCount;
        reply["synthetic"] = true;
        reply["threadId"] = GetCurrentThreadId();
        return nullptr;
    }
};

struct SyntheticInitialVR : SyntheticPlayer {
    static inline std::uint32_t cell = 0;
    static inline unsigned observations = 0;
    static inline std::function<void()> beforeReturn;

    static std::uint32_t ObserveVRInitialCell()
    {
        ++observations;
        if (beforeReturn) {
            beforeReturn();
        }
        return cell;
    }
};

void CheckInitialVR(const SKSE::TaskInterface* queue)
{
    using VRProvider = autotest::observation::Provider<SyntheticInitialVR>;
    constexpr auto requested =
        R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":1000})";
    constexpr auto shortRequest =
        R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":100})";
    const auto registerTask = [&](auto& provider) {
        auto queued = NextTask();
        OnEvent(provider, Message::kDataLoaded);
        Require(queued.wait_for(2s) == std::future_status::ready, "started a deferred affinity proof");
        Run(queued.get());
    };
    const auto scheduled = [&](auto& provider, const char* packet, auto consume) {
        auto next = NextTask();
        auto result = std::async(std::launch::async, [&] { return provider.HandleRequest(packet); });
        Require(next.wait_for(2s) == std::future_status::ready, "initial read queued one task");
        consume(next.get());
        return result.get();
    };
    VRProvider reader(queue, true);
    registerTask(reader);
    auto plain = reader.HandleRequest(capabilities);
    Require(plain["lifecycleEpoch"] == 0 && plain["error"] == "world_unavailable" &&
            SyntheticInitialVR::observations == 0, "plain discovery cannot activate the cold world");
    Require(scheduled(reader, requested, Run)["error"] == "world_unavailable",
            "unsettled engine observation keeps native epoch zero");

    SyntheticInitialVR::cell = 0x0601A5C6;
    Require(scheduled(reader, requested, [](Delegate* pending) {
                std::async(std::launch::async, Run, pending).get();
            })["error"] == "wrong_task_thread" && SyntheticInitialVR::observations == 1,
            "cold observation cannot read from a worker");

    auto next = NextTask();
    auto expired = std::async(std::launch::async, [&] { return reader.HandleRequest(shortRequest); });
    Require(next.wait_for(2s) == std::future_status::ready, "timed cold task was queued");
    auto* lateTask = next.get();
    Require(expired.get()["error"] == "snapshot_deadline_elapsed", "bounded cold task wait");
    Run(lateTask);
    Require(SyntheticInitialVR::observations == 1, "an expired callback cannot read or seed");

    const auto cold = scheduled(reader, requested, Run);
    Require(cold["initialWorld"]["cellFormId"] == SyntheticInitialVR::cell && cold["lifecycleEpoch"] == 1 &&
            cold["ok"] == true && reader.HasActiveWorld(1), "native ready observation publishes one read-only epoch");
    Require(reader.HandleRequest(requested) == cold && SyntheticInitialVR::observations == 2,
            "a repeated capability returns the same seed with no new observation");
    const auto actualRead = scheduled(reader, longerSnapshot, Run);
    Require(actualRead["initialWorld"] == cold["initialWorld"] && actualRead["sample"]["lifecycleEpoch"] == 1,
            "a nonce-bound sample retains the initial provenance");
    SyntheticPlayer::sampleCount = 0;

    OnEvent(reader, Message::kPreLoadGame);
    OnEvent(reader, Message::kPostLoadGame);
    Require(reader.HandleRequest(requested)["error"] == "world_unavailable",
            "a failed load cannot reopen the initial path");
    OnEvent(reader, Message::kPostLoadGame, true);
    const auto loaded = reader.HandleRequest(requested);
    Require(loaded["lifecycleEpoch"] == 4 && !loaded.contains("initialWorld"),
            "successful native load replaces the initial provenance");

    VRProvider racing(queue, true);
    registerTask(racing);
    SyntheticInitialVR::beforeReturn = [&] { OnEvent(racing, Message::kPreLoadGame); };
    const auto refused = scheduled(racing, requested, Run);
    SyntheticInitialVR::beforeReturn = {};
    Require(refused["error"] == "world_changed_after_snapshot" && !racing.HasActiveWorld(1) &&
            !refused.contains("initialWorld"), "a native notification crossing the observation wins publication");

    VRProvider legacy(queue);
    registerTask(legacy);
    Require(legacy.HandleRequest(requested)["error"] == "world_unavailable",
            "ordinary SE or legacy dispatch cannot opt in");
}

autotest::observation::SEWindowCensus syntheticWindows;
unsigned windowChecks = 0;
DWORD windowOwnerProcess = 0;

autotest::observation::SEWindowCensus FakeSEWindows(DWORD process) noexcept
{
    ++windowChecks;
    windowOwnerProcess = process;
    return syntheticWindows;
}

void CheckAnchoredSE(const SKSE::TaskInterface* queue)
{
    const auto sse = SKSE::RUNTIME_SSE_1_7_104;
    const auto vr = SKSE::RUNTIME_VR_1_4_15;
    Require(ExactSEThreadRuntime(sse, false, false, sse) &&
            !ExactSEThreadRuntime(vr, false, true, vr) && !ExactSEThreadRuntime(sse, true, false, sse) &&
            !ExactSEThreadRuntime(sse, false, true, sse) && !ExactSEThreadRuntime(sse, false, false, vr),
            "only the exact matching desktop runtime uses startup authority");

    using Reader = autotest::observation::Provider<SyntheticPlayer>;
    Reader reader(queue);
    reader.CaptureStartupThread(true, FakeSEWindows);
    const auto startup = GetCurrentThreadId();
    const auto hwnd = reinterpret_cast<HWND>(1);
    syntheticWindows = {true, 1, hwnd, startup};
    auto next = NextTask();
    OnEvent(reader, Message::kDataLoaded);
    Require(next.wait_for(2s) == std::future_status::ready, "SE deferred probe is queued");

    const auto probe = std::async(std::launch::async, [task = next.get()] {
        Run(task);
        return GetCurrentThreadId();
    }).get();
    Require(probe != startup, "startup and deferred probe are independently observed");
    OnEvent(reader, Message::kNewGame);
    const auto ready = reader.HandleRequest(capabilities);
    Require(ready["ok"] == true && ready["taskAuthority"]["startupTid"] == startup &&
            ready["taskAuthority"]["probeTid"] == probe && ready["taskAuthority"]["authorityTid"] == startup &&
            ready["taskAuthority"]["snapshotQueue"] == "skse_ui_task" &&
            ready["taskAuthority"]["evidenceStage"] == "listener" &&
            windowOwnerProcess == GetCurrentProcessId(), "worker queue probe cannot replace the live startup authority");

    const auto request = [&](auto consume) {
        auto sent = NextUITask();
        auto worker = std::async(std::launch::async, [&] { return reader.HandleRequest(longerSnapshot); });
        Require(sent.wait_for(2s) == std::future_status::ready, "the SE sample uses the separate UI queue");
        consume(sent.get());
        return worker.get();
    };

    const auto good = request(RunUI);
    Require(good["available"] == true && good["taskAuthority"]["currentTid"] == startup &&
            good["taskAuthority"]["snapshotQueue"] == "skse_ui_task" &&
            good["taskAuthority"]["evidenceStage"] == "callback" &&
            good["sample"]["requestNonce"] == "0123456789abcdef0123456789abcdef" &&
            SyntheticPlayer::sampleCount == 1, "real startup thread samples once through the same HWND");
    const auto wrong = request([](UIDelegate* task) { std::async(std::launch::async, RunUI, task).get(); });
    Require(wrong["error"] == "wrong_task_thread" && wrong["taskAuthority"]["currentTid"] != startup &&
            wrong["taskAuthority"]["evidenceStage"] == "callback" &&
            wrong["taskAuthority"]["handleWait"] == WAIT_TIMEOUT && SyntheticPlayer::sampleCount == 1,
            "worker UI callback is diagnosable and has not accessed the actor");

    const auto changed = request([](UIDelegate* task) {
        syntheticWindows.window = reinterpret_cast<HWND>(2);
        RunUI(task);
    });
    Require(changed["error"] == "game_window_lease_changed" && SyntheticPlayer::sampleCount == 1,
            "new eligible HWND cannot replace the queued request lease");

    syntheticWindows = {true, 1, hwnd, startup};
    const auto stale = request([&](UIDelegate* task) {
        OnEvent(reader, Message::kPreLoadGame);
        RunUI(task);
    });
    Require(stale["error"] == "world_changed_after_snapshot" && SyntheticPlayer::sampleCount == 1,
            "an admitted UI request cannot read after its captured world ends");
    OnEvent(reader, Message::kPostLoadGame, true);

    auto held = NextUITask();
    auto waits = std::async(std::launch::async, [&] { return reader.HandleRequest(snapshot); });
    Require(held.wait_for(2s) == std::future_status::ready, "the UI task can be retained without delivery");
    auto* const late = held.get();
    const auto timeout = waits.get();
    Require(timeout["error"] == "snapshot_deadline_elapsed" &&
            timeout["taskAuthority"]["evidenceStage"] == "listener", "an undelivered UI task times out");
    auto noSecond = NextUITask();
    auto retry = std::async(std::launch::async, [&] { return reader.HandleRequest(longerSnapshot); });
    Require(retry.get()["error"] == "snapshot_ui_task_unresolved" &&
            noSecond.wait_for(0ms) == std::future_status::timeout, "unresolved UI work cannot accumulate");
    RunUI(late);
    Require(SyntheticPlayer::sampleCount == 1, "late UI task cannot read after the listener has returned");
    Require(request(RunUI)["available"] == true && SyntheticPlayer::sampleCount == 2,
            "real callback retirement permits a fresh request");

    bool preparing = true;
    SyntheticPlayer::beforeDescribe = [startup, &preparing] {
        if (GetCurrentThreadId() == startup && std::exchange(preparing, false)) {
            std::this_thread::sleep_for(550ms);
        }
    };
    auto slow = NextUITask();
    constexpr auto preparation = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":500})";
    auto duringPreparation = std::async(std::launch::async, [&] { return reader.HandleRequest(preparation); });
    Require(slow.wait_for(2s) == std::future_status::ready, "the UI read reaches its callback before preparation");
    RunUI(slow.get());
    const auto elapsed = duringPreparation.get();
    SyntheticPlayer::beforeDescribe = {};
    Require(!preparing && elapsed["error"] == "snapshot_deadline_elapsed" && SyntheticPlayer::sampleCount == 2,
            "response preparation can exhaust the deadline before the first actor read");

    const SKSE::Impl::SKSETaskInterface oldProxy{1, Queue, nullptr};
    Reader oldABI(reinterpret_cast<const SKSE::TaskInterface*>(&oldProxy));
    oldABI.CaptureStartupThread(true, FakeSEWindows);
    next = NextTask();
    OnEvent(oldABI, Message::kDataLoaded);
    Require(next.wait_for(2s) == std::future_status::ready, "ordinary probe is still usable with the old ABI");
    Run(next.get());
    OnEvent(oldABI, Message::kNewGame);
    auto unsupported = std::async(std::launch::async, [&] { return oldABI.HandleRequest(longerSnapshot); });
    Require(unsupported.get()["error"] == "skse_ui_tasks_unavailable",
            "the old ABI cannot submit a UI task or fall back to ordinary dispatch");

    syntheticWindows = {true, 2, hwnd, startup};
    Require(reader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
            "more than one eligible HWND blocks authority");
    syntheticWindows = {false, 1, hwnd, startup};
    Require(reader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
            "incomplete census cannot authorize a sample");
    Require(reader.HandleRequest(longerSnapshot)["error"] == "listener_on_game_thread",
            "the original thread cannot wait even when its lease is absent");
    syntheticWindows = {true, 1, hwnd, probe};
    Require(reader.HandleRequest(capabilities)["error"] == "task_thread_unavailable",
            "window owner must agree with the original startup thread");

    const auto before = windowChecks;
    Reader legacy(queue);
    legacy.CaptureStartupThread(false, FakeSEWindows);
    next = NextTask();
    OnEvent(legacy, Message::kDataLoaded);
    Require(next.wait_for(2s) == std::future_status::ready, "legacy probe queued");
    Run(next.get());
    OnEvent(legacy, Message::kNewGame);
    Require(legacy.HandleRequest(capabilities)["ok"] == true && windowChecks == before,
            "legacy authorization never reads the SE window census");
    next = NextTask();
    auto legacyRead = std::async(std::launch::async, [&] { return legacy.HandleRequest(longerSnapshot); });
    Require(next.wait_for(2s) == std::future_status::ready, "legacy snapshots still use the ordinary queue");
    Run(next.get());
    Require(legacyRead.get()["available"] == true && windowChecks == before,
            "the scoped UI route leaves legacy dispatch and reads intact");
    SyntheticPlayer::sampleCount = 0;
}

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
        const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, QueueUI};
        auto* queue = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
        TestDispatchBoundaries();
        CheckInitialVR(queue);
        CheckAnchoredSE(queue);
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
        const auto refused = worker.get();
        Require(refused["error"] == "wrong_task_thread" && SyntheticPlayer::sampleCount == 1 &&
                refused["taskAuthority"]["mode"] == "deferred_probe" &&
                refused["taskAuthority"]["probeTid"] == GetCurrentThreadId() &&
                refused["taskAuthority"]["currentTid"] != GetCurrentThreadId() &&
                refused["taskAuthority"]["handleWait"] == WAIT_TIMEOUT,
                "legacy dispatch mismatch is diagnosed without sampling or rebinding");
        std::cout << "Passed native parser, identity, lifecycle and task-queue checks with synthetic snapshots.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
