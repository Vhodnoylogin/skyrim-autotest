// Link with the pinned SDK and API companion. The harness never invokes the
// SKSE load export or calls an engine function. Task and pump delivery are stubbed.
#include "OwnedSnapshotExample.cpp"

#include <atomic>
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

using PumpClock = std::chrono::steady_clock;
using PumpSample = std::function<void(std::uintptr_t)>;
constexpr std::uintptr_t firstPumpReturn = 0x65139D;
constexpr std::uintptr_t secondPumpReturn = 0x6513D2;
constexpr std::uintptr_t firstVRPumpReturn = 0x005B6DCB;
constexpr std::uintptr_t secondVRPumpReturn = 0x005B6E01;

struct PumpDelivery {
    autotest::observation::SEWindowCensus window;
    PumpClock::time_point deadline;
    PumpSample sample;
};

std::promise<PumpDelivery> queuedPump;

std::future<PumpDelivery> NextPump()
{
    queuedPump = std::promise<PumpDelivery>();
    return queuedPump.get_future();
}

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
    static inline std::function<void()> beforeDescribe;
    static inline std::atomic<const char*> pumpFailure{nullptr};
    static inline unsigned pumpCalls = 0;

    static const char* RunPump(const autotest::observation::SEWindowCensus& window,
                               PumpClock::time_point deadline, PumpSample sample, std::function<void()> wait)
    {
        ++pumpCalls;
        queuedPump.set_value({window, deadline, std::move(sample)});
        wait();
        return pumpFailure.exchange(nullptr);
    }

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

struct SyntheticWithoutPump : SyntheticPlayer {
    static void RunPump() = delete;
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

struct SyntheticAnchoredVR : SyntheticInitialVR {
    static inline unsigned pumpCalls = 0;
    static inline std::function<void()> afterWait;

    static bool AcceptsVRPumpCaller(std::uintptr_t rva) noexcept { return rva == firstVRPumpReturn; }

    static const char* RunVRPump(const autotest::observation::SEWindowCensus& window,
                                 PumpClock::time_point deadline, PumpSample sample, std::function<void()> wait)
    {
        ++pumpCalls;
        queuedPump.set_value({window, deadline, std::move(sample)});
        wait();
        if (afterWait) {
            afterWait();
        }
        return pumpFailure.exchange(nullptr);
    }
};

struct SyntheticWithoutVRPump : SyntheticAnchoredVR {
    static void RunVRPump() = delete;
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

void CheckAnchoredVR(const SKSE::TaskInterface* queue)
{
    using autotest::observation::SKSETaskThread;
    using Reader = autotest::observation::Provider<SyntheticAnchoredVR>;
    constexpr auto coldRequest =
        R"({"kind":"autotest_example_player","action":"capabilities","timeoutMs":2000})";
    const auto startup = GetCurrentThreadId();
    const auto hwnd = reinterpret_cast<HWND>(3);
    syntheticWindows = {true, 1, hwnd, startup};
    SyntheticInitialVR::cell = 0x0601A5C6;
    SyntheticInitialVR::observations = 0;

    Reader reader(queue, true);
    reader.CaptureStartupThread(SKSETaskThread::Mode::vrWindow, FakeSEWindows);
    auto ordinaryQueue = NextTask();
    OnEvent(reader, Message::kDataLoaded);
    Require(ordinaryQueue.wait_for(0ms) == std::future_status::timeout,
            "a VR outer pump does not infer authority from an SKSE queue probe");
    const auto plain = reader.HandleRequest(capabilities);
    Require(plain["error"] == "world_unavailable" && plain["lifecycleEpoch"] == 0 &&
            SyntheticAnchoredVR::pumpCalls == 0, "plain VR discovery cannot activate the cold world");
    Require(reader.HandleRequest(coldRequest)["error"] == "listener_on_game_thread",
            "VR must never block the retained pump owner");

    const auto request = [&](const char* packet, auto consume) {
        auto sent = NextPump();
        auto listener = std::async(std::launch::async, [&] { return reader.HandleRequest(packet); });
        Require(sent.wait_for(2s) == std::future_status::ready, "VR arms one independent pump request");
        const auto delivery = sent.get();
        Require(delivery.window.window == hwnd && delivery.window.thread == startup &&
                delivery.deadline > PumpClock::now(), "VR passes the original window lease and deadline");
        consume(delivery.sample);
        auto reply = listener.get();
        Require(ordinaryQueue.wait_for(0ms) == std::future_status::timeout,
                "VR observation does not fall back to an SKSE queue");
        return reply;
    };
    const auto deliver = [](const PumpSample& sample) { sample(firstVRPumpReturn); };

    const auto secondary = request(coldRequest, [](const PumpSample& sample) { sample(secondVRPumpReturn); });
    Require(secondary["error"] == "vr_pump_caller_unverified" &&
            secondary["taskAuthority"]["callerRva"] == secondVRPumpReturn &&
            SyntheticInitialVR::observations == 0,
            "the second observed outer callsite cannot authorize even a cold VR read");

    const auto worker = request(coldRequest, [](const PumpSample& sample) {
        std::async(std::launch::async, sample, firstVRPumpReturn).get();
    });
    Require(worker["error"] == "wrong_task_thread" && worker["taskAuthority"]["startupTid"] == startup &&
            worker["taskAuthority"]["currentTid"] != startup && SyntheticInitialVR::observations == 0,
            "the primary callsite cannot authorize a VR worker callback");

    const auto lostLease = request(coldRequest, [](const PumpSample& sample) {
        syntheticWindows.window = reinterpret_cast<HWND>(4);
        sample(firstVRPumpReturn);
    });
    Require(lostLease["error"] == "game_window_lease_changed" && SyntheticInitialVR::observations == 0,
            "even an otherwise eligible replacement HWND cannot satisfy a captured VR lease");
    syntheticWindows.window = hwnd;

    const auto failedRestore = request(coldRequest, [&](const PumpSample& sample) {
        SyntheticAnchoredVR::pumpFailure.store("vr_pump_import_restore_unverified");
        deliver(sample);
    });
    Require(failedRestore["error"] == "vr_pump_import_restore_unverified" && !failedRestore.contains("initialWorld") &&
            !failedRestore["taskAuthority"].contains("importRestored") && !reader.HasActiveWorld(1) &&
            SyntheticInitialVR::observations == 1,
            "a cold observation is not published or activated before import restoration");

    const auto cold = request(coldRequest, deliver);
    Require(cold["ok"] == true && cold["lifecycleEpoch"] == 1 && reader.HasActiveWorld(1) &&
            cold["initialWorld"]["cellFormId"] == SyntheticInitialVR::cell &&
            cold["taskAuthority"]["mode"] == "vr_startup_and_window" &&
            cold["taskAuthority"]["snapshotTransport"] == "vr_peek_message_import" &&
            cold["taskAuthority"]["callerRva"] == firstVRPumpReturn &&
            cold["taskAuthority"]["importRestored"] == true &&
            SyntheticInitialVR::observations == 2 && windowOwnerProcess == GetCurrentProcessId(),
            "a new successful cold attempt publishes the newly observed world and restored VR transport");

    const auto first = request(longerSnapshot, deliver);
    Require(first["available"] == true && first["initialWorld"] == cold["initialWorld"] &&
            first["taskAuthority"]["callerRva"] == firstVRPumpReturn &&
            first["taskAuthority"]["importRestored"] == true &&
            first["sample"]["phase"] == "skse_main_thread_task" &&
            first["sample"]["requestNonce"] == "0123456789abcdef0123456789abcdef" &&
            SyntheticPlayer::sampleCount == 1,
            "an ordinary VR observation retains the wire phase, nonce and initial provenance");

    const auto stale = request(longerSnapshot, [&](const PumpSample& sample) {
        OnEvent(reader, Message::kPreLoadGame);
        deliver(sample);
    });
    Require(!stale.value("available", false) && !stale.contains("sample") && SyntheticPlayer::sampleCount == 1,
            "a native lifecycle transition fences a pending VR callback before it reads the player");
    OnEvent(reader, Message::kPostLoadGame, true);
    const auto recovered = request(longerSnapshot, deliver);
    Require(recovered["available"] == true && recovered["sample"]["lifecycleEpoch"] == 3 &&
            !recovered.contains("initialWorld") && SyntheticPlayer::sampleCount == 2,
            "a fresh owned load permits a new VR observation without initial provenance");

    SyntheticAnchoredVR::afterWait = [] { syntheticWindows.window = reinterpret_cast<HWND>(5); };
    const auto lateLease = request(longerSnapshot, deliver);
    SyntheticAnchoredVR::afterWait = {};
    syntheticWindows.window = hwnd;
    Require(lateLease["error"] == "game_window_lease_changed" && !lateLease.contains("sample") &&
            !lateLease["taskAuthority"].contains("importRestored") && SyntheticPlayer::sampleCount == 3,
            "a window replaced after the read invalidates publication even after the pump restored");

    constexpr auto shortSnapshot =
        R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":500})";
    auto held = NextPump();
    auto waits = std::async(std::launch::async, [&] { return reader.HandleRequest(shortSnapshot); });
    Require(held.wait_for(2s) == std::future_status::ready, "VR can arm without receiving an eligible frame");
    auto late = held.get();
    Require(waits.get()["error"] == "snapshot_deadline_elapsed", "a missing VR frame expires at the original deadline");
    deliver(late.sample);
    Require(SyntheticPlayer::sampleCount == 3, "an expired VR callback cannot read the player");

    autotest::observation::Provider<SyntheticWithoutVRPump> noTransport(queue, true);
    noTransport.CaptureStartupThread(SKSETaskThread::Mode::vrWindow, FakeSEWindows);
    OnEvent(noTransport, Message::kDataLoaded);
    const auto unavailable = std::async(std::launch::async, [&] { return noTransport.HandleRequest(coldRequest); }).get();
    Require(unavailable["error"] == "vr_pump_transport_unavailable" &&
            ordinaryQueue.wait_for(0ms) == std::future_status::timeout && SyntheticInitialVR::observations == 2,
            "an unavailable VR pump does not degrade to legacy task delivery");
    SyntheticPlayer::sampleCount = 0;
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
            ready["taskAuthority"]["snapshotTransport"] == "se_peek_message_import" &&
            ready["taskAuthority"]["evidenceStage"] == "listener" &&
            windowOwnerProcess == GetCurrentProcessId(), "worker queue probe cannot replace the live startup authority");

    const auto request = [&](auto consume) {
        auto sent = NextPump();
        auto worker = std::async(std::launch::async, [&] { return reader.HandleRequest(longerSnapshot); });
        Require(sent.wait_for(2s) == std::future_status::ready, "the exact SE snapshot arms one pump request");
        const auto delivery = sent.get();
        Require(delivery.window.window == hwnd && delivery.window.thread == startup &&
                delivery.deadline > PumpClock::now(), "the pump receives the live HWND and bounded request");
        consume(delivery.sample);
        return worker.get();
    };
    const auto deliverFirst = [](const PumpSample& sample) { sample(firstPumpReturn); };

    const auto good = request(deliverFirst);
    Require(good["available"] == true && good["taskAuthority"]["currentTid"] == startup &&
            good["taskAuthority"]["snapshotTransport"] == "se_peek_message_import" &&
            good["taskAuthority"]["callerRva"] == firstPumpReturn &&
            good["taskAuthority"]["importRestored"] == true &&
            good["taskAuthority"]["evidenceStage"] == "callback" &&
            good["sample"]["phase"] == "skse_main_thread_task" &&
            good["sample"]["requestNonce"] == "0123456789abcdef0123456789abcdef" &&
            SyntheticPlayer::sampleCount == 1, "the original thread samples once through the same HWND");

    const auto wrong = request([](const PumpSample& sample) {
        std::async(std::launch::async, sample, firstPumpReturn).get();
    });
    Require(wrong["error"] == "wrong_task_thread" && wrong["taskAuthority"]["currentTid"] != startup &&
            wrong["taskAuthority"]["evidenceStage"] == "callback" &&
            wrong["taskAuthority"]["handleWait"] == WAIT_TIMEOUT && SyntheticPlayer::sampleCount == 1,
            "a worker callback is diagnosable and has not accessed the actor");

    constexpr auto unapprovedReturn = firstPumpReturn + 1;
    const auto wrongCaller = request([](const PumpSample& sample) { sample(unapprovedReturn); });
    Require(wrongCaller["error"] == "se_pump_caller_unverified" &&
            wrongCaller["taskAuthority"]["callerRva"] == unapprovedReturn &&
            wrongCaller["taskAuthority"]["evidenceStage"] == "callback" &&
            !wrongCaller.contains("sample") && SyntheticPlayer::sampleCount == 1,
            "a nearby return address cannot authorize an actor read");

    const auto changed = request([](const PumpSample& sample) {
        syntheticWindows.window = reinterpret_cast<HWND>(2);
        sample(firstPumpReturn);
    });
    Require(changed["error"] == "game_window_lease_changed" && SyntheticPlayer::sampleCount == 1,
            "a new eligible HWND cannot replace the armed request lease");

    syntheticWindows = {true, 1, hwnd, startup};
    const auto stale = request([&](const PumpSample& sample) {
        OnEvent(reader, Message::kPreLoadGame);
        sample(firstPumpReturn);
    });
    Require(stale["error"] == "world_changed_after_snapshot" && SyntheticPlayer::sampleCount == 1,
            "an armed request cannot read after its captured world ends");
    OnEvent(reader, Message::kPostLoadGame, true);

    constexpr auto timedSnapshot = R"({"kind":"autotest_example_player","action":"snapshot","requestNonce":"0123456789abcdef0123456789abcdef","timeoutMs":500})";
    auto held = NextPump();
    auto waits = std::async(std::launch::async, [&] { return reader.HandleRequest(timedSnapshot); });
    Require(held.wait_for(2s) == std::future_status::ready, "the pump can be armed without delivery");
    auto late = held.get();
    const auto armed = SyntheticPlayer::pumpCalls;
    auto retry = std::async(std::launch::async, [&] { return reader.HandleRequest(longerSnapshot); });
    Require(retry.get()["error"] == "snapshot_already_pending" && SyntheticPlayer::pumpCalls == armed,
            "pending work cannot arm a second pump request");
    const auto timeout = waits.get();
    Require(timeout["error"] == "snapshot_deadline_elapsed" &&
            timeout["taskAuthority"]["evidenceStage"] == "listener", "an undelivered pump request times out");
    late.sample(firstPumpReturn);
    Require(SyntheticPlayer::sampleCount == 1, "a late pump callback cannot read after the listener has returned");

    const auto second = request([](const PumpSample& sample) { sample(secondPumpReturn); });
    Require(second["available"] == true && second["taskAuthority"]["callerRva"] == secondPumpReturn &&
            second["taskAuthority"]["importRestored"] == true && SyntheticPlayer::sampleCount == 2, "retiring a request permits a new read at the other exact site");

    const auto failedRestore = request([&](const PumpSample& sample) {
        SyntheticPlayer::pumpFailure.store("se_pump_import_restore_unverified");
        sample(firstPumpReturn);
    });
    Require(failedRestore["error"] == "se_pump_import_restore_unverified" && failedRestore["ok"] == false &&
            !failedRestore.value("available", false) && !failedRestore.contains("sample") &&
            !failedRestore["taskAuthority"].contains("importRestored") &&
            SyntheticPlayer::sampleCount == 3, "unverified restoration withholds a sample already read by the callback");

    bool preparing = true;
    SyntheticPlayer::beforeDescribe = [startup, &preparing] {
        if (GetCurrentThreadId() == startup && std::exchange(preparing, false)) {
            std::this_thread::sleep_for(550ms);
        }
    };
    auto slow = NextPump();
    auto duringPreparation = std::async(std::launch::async, [&] { return reader.HandleRequest(timedSnapshot); });
    Require(slow.wait_for(2s) == std::future_status::ready, "the pump read reaches its callback before preparation");
    slow.get().sample(firstPumpReturn);
    const auto elapsed = duringPreparation.get();
    SyntheticPlayer::beforeDescribe = {};
    Require(!preparing && elapsed["error"] == "snapshot_deadline_elapsed" && SyntheticPlayer::sampleCount == 3,
            "response preparation can exhaust the deadline before the first actor read");

    autotest::observation::Provider<SyntheticWithoutPump> noPump(queue);
    noPump.CaptureStartupThread(true, FakeSEWindows);
    next = NextTask();
    OnEvent(noPump, Message::kDataLoaded);
    Require(next.wait_for(2s) == std::future_status::ready, "the ordinary probe is independent from the pump");
    Run(next.get());
    OnEvent(noPump, Message::kNewGame);
    next = NextTask();
    auto unsupported = std::async(std::launch::async, [&] { return noPump.HandleRequest(longerSnapshot); });
    Require(unsupported.get()["error"] == "se_pump_transport_unavailable" &&
            next.wait_for(0ms) == std::future_status::timeout && SyntheticPlayer::sampleCount == 3,
            "a provider without pump transport cannot fall back to ordinary dispatch");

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
    const auto pumpsBeforeLegacy = SyntheticPlayer::pumpCalls;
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
    Require(legacyRead.get()["available"] == true && windowChecks == before && SyntheticPlayer::pumpCalls == pumpsBeforeLegacy,
            "the scoped pump route leaves legacy dispatch and reads intact");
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
        const SKSE::Impl::SKSETaskInterface proxy{SKSE::TaskInterface::kVersion, Queue, nullptr};
        auto* queue = reinterpret_cast<const SKSE::TaskInterface*>(&proxy);
        TestDispatchBoundaries();
        CheckInitialVR(queue);
        CheckAnchoredVR(queue);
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
        struct NativeReader : SyntheticAnchoredVR { using NativeStartupWitness = void; };
        using Mode = autotest::observation::SKSETaskThread::Mode;
        for (auto mode : {Mode::seWindow, Mode::vrWindow}) {
            syntheticWindows = {true, 1, reinterpret_cast<HWND>(3), GetCurrentThreadId()};
            autotest::observation::Provider<NativeReader> cold(queue, mode == Mode::vrWindow);
            cold.CaptureStartupThread(mode, FakeSEWindows);
            auto probe = NextTask();
            OnEvent(cold, Message::kDataLoaded);
            if (mode == Mode::seWindow) Run(probe.get());
            const auto admit = [&] {
                auto sent = NextPump();
                auto call = std::async(std::launch::async, [&] { return cold.HandleRequest(capabilities); });
                Require(sent.wait_for(2s) == std::future_status::ready, "cold capability must reach the pump");
                sent.get().sample(mode == Mode::seWindow ? firstPumpReturn : firstVRPumpReturn);
                return call.get();
            };
            NativeReader::cell = 0;
            Require(admit()["error"] == "world_unavailable", "no attached cell");
            NativeReader::cell = 42;
            const auto caps = admit();
            Require(caps.at("lifecycleEpoch") == 1 && caps.at("nativeStartupWitness").at("cellFormId") == 42
                    && cold.HasActiveWorld(1), "plain capabilities establish the witnessed first epoch");
            OnEvent(cold, Message::kPreLoadGame);
            Require(cold.HandleRequest(capabilities)["error"] == "world_unavailable", "no bootstrap during load");
        }
        std::cout << "Passed native parser, identity, lifecycle and task-queue checks with synthetic snapshots.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
