// Exercise the pulse state and the production adapter without loading Skyrim.
#include "OwnedTimedActionExample.cpp"

#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <future>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

namespace {
using autotest::timed_example::ActorIdentity;
using autotest::timed_example::Clock;
using autotest::timed_example::Phase;
using autotest::timed_example::Pulse;
using namespace std::chrono_literals;

constexpr ActorIdentity exampleActor{0xFF000123, 0x00013475, 409};
constexpr ActorIdentity replacement{exampleActor.reference, exampleActor.base, 410};
constexpr std::string_view nonce = "c468ebe1c2a841ddbd5a211f0d5b47c8";
constexpr std::string_view nextNonce = "a468ebe1c2a841ddbd5a211f0d5b47c9";
constexpr std::uint64_t epoch = 4;
constexpr float original = 1.f;
constexpr float pulsed = .5f;

bool SameActor(const ActorIdentity& left, const ActorIdentity& right)
{
    return left.reference == right.reference && left.base == right.base &&
           left.runtimeHandle == right.runtimeHandle;
}

void Require(bool condition, const char* reason)
{
    if (!condition) {
        throw std::runtime_error(reason);
    }
}

struct Fixture {
    Pulse pulse;
    std::optional<ActorIdentity> current = exampleActor;
    Clock::time_point tick{10s};
    float alpha = original;
    bool acceptWakeup = true;
    bool allowWrite = true;
    std::vector<float> writes;
    std::vector<std::pair<std::uint64_t, Clock::time_point>> wakeups;

    Fixture() { Transition(epoch, true); }

    auto Reader()
    {
        return [this](const ActorIdentity& target) -> std::optional<float> {
            if (!current || !SameActor(*current, target)) {
                return std::nullopt;
            }
            return alpha;
        };
    }

    auto Writer()
    {
        return [this](const ActorIdentity& target, float value) {
            Require(current && SameActor(*current, target), "attempt to write an older actor incarnation");
            writes.push_back(value);
            if (allowWrite) {
                alpha = value;
            }
            return allowWrite;
        };
    }

    auto Now() { return [this] { return tick; }; }

    void Transition(std::uint64_t generation, bool active)
    {
        pulse.Transition(generation, active, Reader(), Writer());
    }

    void Observe(const ActorIdentity& target = exampleActor)
    {
        pulse.Baseline(target, alpha, tick);
    }

    bool Start(const ActorIdentity& target = exampleActor, std::string_view id = nonce)
    {
        auto schedule = [this](std::uint64_t generation, Clock::time_point due) {
            wakeups.emplace_back(generation, due);
            return acceptWakeup;
        };
        return pulse.Start(target, id, Reader(), Writer(), schedule, Now());
    }

    void Finish(std::uint64_t generation)
    {
        pulse.Finish(generation, Reader(), Writer(), Now());
    }
};

void CheckCompletedPulse()
{
    Fixture fixture;
    const auto baseline = fixture.tick;
    fixture.Observe();
    fixture.tick += 20ms;
    const auto applied = fixture.tick;
    Require(fixture.Start(), "fresh observed actor accepts the pulse");
    Require(fixture.pulse.phase() == Phase::pending && fixture.alpha == pulsed &&
                fixture.writes == std::vector{pulsed}, "exactly one observed apply before wakeup");
    Require(fixture.wakeups.size() == 1 && fixture.wakeups.front().first == epoch,
        "one wakeup associated with the original epoch");
    const auto due = fixture.wakeups.front().second;
    Require(due == applied + 120ms, "wakeup is scheduled 120 ms from apply");

    Require(!fixture.Start() && !fixture.Start(exampleActor, nextNonce), "busy or duplicate operation cannot write again");
    fixture.tick = due - 1ms;
    fixture.Finish(epoch);
    Require(fixture.pulse.phase() == Phase::pending && fixture.alpha == pulsed &&
                fixture.writes.size() == 1, "early wakeup cannot reset");
    fixture.tick = due + 13ms;
    fixture.Finish(epoch);
    const auto& receipt = fixture.pulse.receipt();
    Require(fixture.pulse.phase() == Phase::completed && fixture.alpha == original &&
                fixture.writes == std::vector{pulsed, original}, "reset restores the witnessed original once");
    Require(SameActor(receipt.actor, exampleActor) && receipt.nonce == nonce && receipt.epoch == epoch &&
                receipt.applied == applied && receipt.reset == fixture.tick && receipt.reset - receipt.applied == 133ms,
        "receipt contains actual apply and reset times for the same actor and nonce");
    fixture.Finish(epoch);
    fixture.Observe();
    Require(!fixture.Start(exampleActor, nextNonce) && fixture.writes.size() == 2 && fixture.wakeups.size() == 1,
        "duplicate wakeup or second operation within the world is ignored");

    const auto ticks = [](Clock::time_point value) {
        return std::chrono::duration_cast<std::chrono::nanoseconds>(value.time_since_epoch()).count();
    };
    fixture.tick += 1ms;
    const auto readback = fixture.Reader()(exampleActor);
    Require(readback && *readback == original, "independent readback sees restored alpha");
    std::cout << "{\"scenario\":\"native-fake-engine-timed-pulse\",\"operationNonce\":\"" << receipt.nonce
              << "\",\"lifecycleEpoch\":" << receipt.epoch << ",\"reference\":" << receipt.actor.reference
              << ",\"base\":" << receipt.actor.base << ",\"runtimeHandle\":" << receipt.actor.runtimeHandle
              << ",\"baselineMonotonicNs\":" << ticks(baseline)
              << ",\"appliedSequence\":1,\"appliedMonotonicNs\":" << ticks(receipt.applied)
              << ",\"resetSequence\":2,\"resetMonotonicNs\":" << ticks(receipt.reset)
              << ",\"readbackMonotonicNs\":" << ticks(fixture.tick)
              << ",\"alphaAfter\":" << *readback << "}\n";
}

void CheckAdmissionAndFailedWakeup()
{
    Fixture noBaseline;
    Require(!noBaseline.Start() && noBaseline.writes.empty(), "fresh same-world baseline is required");

    Fixture sameTick;
    sameTick.Observe();
    Require(!sameTick.Start() && sameTick.writes.empty(), "apply clock must advance past the baseline");

    Fixture wrongHandle;
    wrongHandle.Observe();
    wrongHandle.tick += 1ms;
    Require(!wrongHandle.Start(replacement) && wrongHandle.writes.empty(), "different runtime handle cannot start");

    Fixture wrongNonce;
    wrongNonce.Observe();
    wrongNonce.tick += 1ms;
    Require(!wrongNonce.Start(exampleActor, "wrong nonce") && wrongNonce.writes.empty(), "invalid nonce cannot start");

    Fixture changedAlpha;
    changedAlpha.alpha = .875f;
    changedAlpha.Observe();
    changedAlpha.tick += 1ms;
    Require(!changedAlpha.Start() && changedAlpha.writes.empty(), "fixture must have witnessed original alpha");

    Fixture fixture;
    fixture.Observe();
    fixture.tick += 1ms;
    fixture.acceptWakeup = false;
    Require(!fixture.Start() && fixture.wakeups.size() == 1 && fixture.alpha == original &&
                fixture.pulse.phase() != Phase::completed,
        "failed scheduling never leaves modified alpha or a completion receipt");
    fixture.tick += 1s;
    fixture.Finish(epoch);
    Require(fixture.alpha == original && fixture.pulse.phase() != Phase::completed,
        "a late task cannot complete an unaccepted pulse");
}

void CheckActorReplacementAndExternalWrite()
{
    for (const auto replaced : {true, false}) {
        Fixture fixture;
        fixture.Observe();
        fixture.tick += 1ms;
        Require(fixture.Start(), "start before concurrent actor change");
        if (replaced) {
            fixture.current = replacement;
        }
        fixture.alpha = .625f;
        fixture.tick = fixture.wakeups.front().second;
        fixture.Finish(epoch);
        Require(fixture.pulse.phase() != Phase::completed && fixture.alpha == .625f &&
                    fixture.writes == std::vector{pulsed}, "never clobber a different actor or a newer alpha");
    }
}

void CheckWorldTransition()
{
    Fixture fixture;
    fixture.Observe();
    fixture.tick += 10ms;
    Require(fixture.Start(), "start before lifecycle transition");
    const auto oldDue = fixture.wakeups.front().second;
    fixture.Transition(epoch + 1, false);
    Require(fixture.alpha == original && fixture.writes == std::vector{pulsed, original} &&
                fixture.pulse.phase() != Phase::completed, "world invalidation undoes its own alpha without a timed receipt");
    Require(!fixture.Start(), "inactive world cannot start another pulse");

    fixture.Transition(epoch + 2, true);
    fixture.current = replacement;
    fixture.Observe(replacement);
    fixture.tick += 15ms;
    Require(fixture.Start(replacement, nextNonce), "new-world baseline binds the replacement separately");
    fixture.tick = oldDue;
    fixture.Finish(epoch);
    Require(fixture.alpha == pulsed && fixture.writes.size() == 3 && fixture.pulse.phase() == Phase::pending,
        "late task from an older world cannot reset the current pulse");
    fixture.tick = fixture.wakeups.back().second;
    fixture.Finish(epoch + 2);
    Require(fixture.pulse.phase() == Phase::completed && fixture.alpha == original &&
                SameActor(fixture.pulse.receipt().actor, replacement), "only the current world can complete the current actor");
}

void CheckUnverifiedNativeWrite()
{
    Fixture applyFailure;
    applyFailure.Observe();
    applyFailure.tick += 1ms;
    applyFailure.allowWrite = false;
    Require(!applyFailure.Start() && applyFailure.writes == std::vector{pulsed} &&
                applyFailure.alpha == original &&
                applyFailure.pulse.phase() != Phase::completed, "unverified apply cannot issue a completed receipt");

    Fixture resetFailure;
    resetFailure.Observe();
    resetFailure.tick += 1ms;
    Require(resetFailure.Start(), "start before simulated restore failure");
    resetFailure.allowWrite = false;
    resetFailure.tick = resetFailure.wakeups.front().second;
    resetFailure.Finish(epoch);
    Require(resetFailure.pulse.phase() != Phase::completed && resetFailure.alpha == pulsed,
        "unverified reset cannot issue a completed receipt");
    resetFailure.allowWrite = true;
    resetFailure.Transition(epoch + 1, false);
    Require(resetFailure.alpha == original && resetFailure.pulse.phase() != Phase::completed &&
                resetFailure.writes == std::vector{pulsed, original, original},
        "lifecycle still cleans up the exact unreset pulse without claiming completion");
}

// SKSE's test proxy owns each delegate exactly once. Dispatch happens outside
// both the listener and lifecycle callback thread.
class TaskPipe {
public:
    TaskPipe() : proxy_{SKSE::TaskInterface::kVersion, Enqueue, nullptr}
    {
        selected_ = this;
        thread_ = std::thread([this] { Dispatch(); });
    }

    ~TaskPipe()
    {
        {
            std::scoped_lock lock(mutex_);
            closed_ = true;
        }
        ready_.notify_one();
        thread_.join();
        selected_ = nullptr;
    }

    const SKSE::TaskInterface* Interface() const
    {
        return reinterpret_cast<const SKSE::TaskInterface*>(&proxy_);
    }

    template <class Callback>
    auto Call(Callback callback)
    {
        auto task = std::make_shared<std::packaged_task<std::invoke_result_t<Callback>()>>(std::move(callback));
        auto result = task->get_future();
        Interface()->AddTask([task] { (*task)(); });
        Require(result.wait_for(3s) == std::future_status::ready, "native adapter queue stopped responding");
        return result.get();
    }

    std::promise<void> Hold()
    {
        std::promise<void> completion;
        auto tail = std::make_shared<std::future<void>>(completion.get_future());
        Interface()->AddTask([tail] { tail->wait(); });
        return completion;
    }

private:
    using Delegate = SKSE::Impl::TaskDelegate;

    static void Enqueue(void* delegate)
    {
        auto& pipe = *selected_;
        {
            std::scoped_lock lock(pipe.mutex_);
            pipe.pending_.push_back(static_cast<Delegate*>(delegate));
        }
        pipe.ready_.notify_one();
    }

    void Dispatch()
    {
        for (;;) {
            Delegate* task;
            {
                std::unique_lock lock(mutex_);
                ready_.wait(lock, [this] { return closed_ || !pending_.empty(); });
                if (pending_.empty()) {
                    return;
                }
                task = pending_.front();
                pending_.pop_front();
            }
            task->Run();
            task->Dispose();
        }
    }

    inline static TaskPipe* selected_ = nullptr;
    SKSE::Impl::SKSETaskInterface proxy_;
    std::mutex mutex_;
    std::condition_variable ready_;
    std::deque<Delegate*> pending_;
    bool closed_ = false;
    std::thread thread_;
};

class TransitionGate {
public:
    void WaitInsidePolicy()
    {
        entered_.set_value();
        Require(release_.get_future().wait_for(5s) == std::future_status::ready,
                "lifecycle test failed to release the suspended callback");
    }

    void WaitForEntry()
    {
        Require(entered_.get_future().wait_for(2s) == std::future_status::ready,
                "lifecycle notification did not enter its policy");
    }

    void Release() { release_.set_value(); }

private:
    std::promise<void> entered_;
    std::promise<void> release_;
};

struct NativeTimedPolicy : ExampleTiming {
    static std::uint32_t ObserveVRInitialCell() { return 0x0601A5C6; }
    static inline GamePulse* action = nullptr;
    static inline TransitionGate* firstNotification = nullptr;
    static inline TransitionGate* secondNotification = nullptr;

    static const char* Sample(Json& reply, std::uint32_t target, std::string_view requestNonce)
    {
        return action->Sample(reply, target, requestNonce);
    }

    static void OnTransition(std::uint64_t generation, bool loaded, std::uint32_t event)
    {
        if (generation == 4 && firstNotification) {
            firstNotification->WaitInsidePolicy();
        }
        if (generation == 5 && secondNotification) {
            secondNotification->WaitInsidePolicy();
        }
        action->Transition(generation, loaded, event);
    }
};

using TestProvider = autotest::observation::Provider<NativeTimedPolicy>;

GamePulse::Submit ModeledDispatch(TaskPipe& pipe)
{
    return [&pipe](Clock::time_point, GamePulse::Work act, GamePulse::Work) {
        pipe.Interface()->AddTask(std::move(act));
        return true;
    };
}
TestProvider* testProvider = nullptr;
float nativeAlpha = original;
std::vector<float> nativeWrites;
unsigned nativeLookups = 0;
std::atomic_bool testFenceActive{true};
bool closeFenceOnRead = false;

bool TestTaskThread() noexcept { return testProvider->IsTaskThread(); }
bool TestActiveWorld(std::uint64_t generation) noexcept
{
    return testFenceActive && testProvider->HasActiveWorld(generation);
}

std::optional<ActorIdentity> TestIdentify(std::uint32_t target, bool)
{
    Require(TestTaskThread(), "identification escaped the SKSE task thread");
    ++nativeLookups;
    return target == exampleActor.reference ? std::optional{exampleActor} : std::nullopt;
}

std::optional<float> TestRead(const ActorIdentity& target)
{
    Require(TestTaskThread() && target == exampleActor, "alpha read escaped the owned task or actor");
    if (closeFenceOnRead) {
        testFenceActive = false;
    }
    return nativeAlpha;
}

bool TestWrite(const ActorIdentity& target, float alpha, const WritePermission& permitted)
{
    Require(TestTaskThread() && target == exampleActor, "alpha write escaped the owned task or actor");
    if (!permitted()) {
        return false;
    }
    nativeAlpha = alpha;
    nativeWrites.push_back(alpha);
    return true;
}

void CheckReadOnlyInitialWorld()
{
    using Message = SKSE::MessagingInterface;
    TaskPipe pipe;
    TestProvider reader(pipe.Interface(), true);
    testProvider = &reader;
    GamePulse action(TestTaskThread, TestActiveWorld, {TestIdentify, TestRead, TestWrite});
    NativeTimedPolicy::action = &action;
    action.Initialize(ModeledDispatch(pipe));
    Message::Message data{"SKSE", Message::kDataLoaded, 0, nullptr};
    reader.OnMessage(&data);
    Require(pipe.Call([] { return TestTaskThread(); }), "VR initial capability has a proved task thread");

    const auto caps = reader.HandleRequest(
        R"({"kind":"autotest_example_timing","action":"capabilities","timeoutMs":1000})");
    Require(caps["ok"] == true && caps["lifecycleEpoch"] == 1 && caps.contains("initialWorld"),
            "timed provider can declare its read interface in the first VR world");
    Require(!action.Accept(exampleActor.reference, nonce) && nativeWrites.empty(),
            "initial observation confers no timed write authority");

    Message::Message loaded{"SKSE", Message::kPostLoadGame, 0, reinterpret_cast<void*>(1)};
    reader.OnMessage(&loaded);
    const auto after = reader.HandleRequest(R"({"kind":"autotest_example_timing","action":"capabilities"})");
    Require(after["lifecycleEpoch"] == 2 && !after.contains("initialWorld"),
            "only the genuine SKSE activation replaces the read-only seed");
}

void CheckNativeAdapterQueue()
{
    using Message = SKSE::MessagingInterface;
    TaskPipe pipe;
    TestProvider reader(pipe.Interface());
    testProvider = &reader;
    GamePulse action(TestTaskThread, TestActiveWorld, {TestIdentify, TestRead, TestWrite});
    NativeTimedPolicy::action = &action;
    action.Initialize(ModeledDispatch(pipe));
    const auto notify = [&](std::uint32_t event, bool loaded = false) {
        Message::Message message{"SKSE", event, 0, loaded ? reinterpret_cast<void*>(1) : nullptr};
        reader.OnMessage(&message);
    };
    notify(Message::kNewGame);

    const auto envelope = [](std::uint64_t generation) -> Json {
        return {{"lifecycleEpoch", generation},
                {"process", {{"pid", 100}, {"createdFileTime100ns", 12345}}}};
    };
    auto offThreadReply = envelope(1);
    const auto* offThreadError = action.Sample(offThreadReply, exampleActor.reference, "");
    Require(offThreadError && std::string_view(offThreadError) == "timed_action_world_unavailable" &&
                !action.Accept(exampleActor.reference, nonce),
            "foreign callback cannot read or acquire the uninitialized world");

    notify(Message::kDataLoaded);
    Require(pipe.Call([] { return TestTaskThread(); }) && !TestTaskThread(),
            "dispatch independently establishes the task thread, distinct from event and VM callers");
    const auto sample = [&](std::uint64_t generation, std::string_view requestedNonce = "") {
        return pipe.Call([&] {
            auto reply = envelope(generation);
            if (const auto* error = action.Sample(reply, exampleActor.reference, requestedNonce)) {
                reply["error"] = error;
            }
            return reply;
        });
    };
    const auto inspect = [&](const Json& request) {
        Json response;
        const auto args = request.dump();
        TestProvider::Handle(&reader, args.c_str(), &response,
                             [](void* sink, const char* raw) { *static_cast<Json*>(sink) = Json::parse(raw); });
        pipe.Call([] {});
        return response;
    };
    const auto capabilities = [&] {
        // This read does not dispatch a task.
        return reader.HandleRequest(R"({"kind":"autotest_example_timing","action":"capabilities"})");
    };
    const Json snapshot = {{"kind", ExampleTiming::kind}, {"action", "snapshot"},
                           {"requestNonce", "0123456789abcdef0123456789abcdef"},
                           {"targetFormId", exampleActor.reference}};

    Require(sample(1)["timing"]["status"] == "idle", "first true task synchronizes foreign New Game event");
    const auto first = inspect(snapshot);
    Require(first["sample"]["lifecycleEpoch"] == 1 && first["sample"]["phase"] == "skse_main_thread_task",
            "public inspect reports the settled epoch on the verified task thread");
    Require(action.Accept(exampleActor.reference, nonce) && !action.Accept(exampleActor.reference, nonce),
            "VM claims the pulse once without executing any actor access itself");

    Json done;
    const auto deadline = Clock::now() + 3s;
    do {
        done = sample(1, nonce);
        if (done["timing"]["status"] == "completed") {
            break;
        }
        std::this_thread::sleep_for(5ms);
    } while (Clock::now() < deadline);
    Require(done["timing"]["status"] == "completed", "Win32 timer only enqueues reset; the task publishes it");
    const auto& edges = done["timing"]["edges"];
    const auto held = edges[1]["producerMonotonicNs"].get<std::int64_t>() -
                      edges[0]["producerMonotonicNs"].get<std::int64_t>();
    Require(held >= std::chrono::duration_cast<std::chrono::nanoseconds>(Pulse::hold).count() &&
                pipe.Call([] { return nativeWrites; }) == std::vector{pulsed, original},
            "the modeled TaskInterface records one real bounded apply and reset");

    notify(Message::kPostLoadGame, true);
    Require(sample(2)["timing"]["status"] == "idle", "foreign PostLoad authorizes a new exact baseline");
    {
        auto gate = pipe.Hold();
        Require(action.Accept(exampleActor.reference, nextNonce), "VM queues apply before save event");
        action.OnSave();
    }
    Require(sample(2, nextNonce)["timing"]["status"] == "refused" &&
                pipe.Call([] { return nativeWrites; }) == std::vector{pulsed, original},
            "foreign Save invalidates queued apply before any actor write or completion");

    notify(Message::kPostLoadGame, true);
    Require(sample(3)["timing"]["status"] == "idle", "prepare next world for lifecycle race");
    TransitionGate firstGate, secondGate;
    NativeTimedPolicy::firstNotification = &firstGate;
    NativeTimedPolicy::secondNotification = &secondGate;
    const auto baselineLookups = pipe.Call([] { return nativeLookups; });
    std::future<void> earlier;
    {
        auto dispatch = pipe.Hold();
        Require(action.Accept(exampleActor.reference, nextNonce), "VM queues apply before lifecycle notification");
        earlier = std::async(std::launch::async, [&] { notify(Message::kPostLoadGame, true); });
        firstGate.WaitForEntry();
    }
    const auto opening = capabilities();
    const auto blocked = inspect(snapshot);
    const auto lookupsAfterStaleWork = pipe.Call([] { return nativeLookups; });
    auto later = std::async(std::launch::async, [&] { notify(Message::kPostLoadGame, true); });
    const auto publicationDeadline = Clock::now() + 2s;
    auto latest = capabilities();
    while (latest["lifecycleEpoch"] != 5 && Clock::now() < publicationDeadline) {
        std::this_thread::yield();
        latest = capabilities();
    }
    firstGate.Release();
    earlier.get();
    secondGate.WaitForEntry();
    const auto afterEarlier = capabilities();
    secondGate.Release();
    later.get();

    Require(opening["lifecycleEpoch"] == 4 && opening["error"] == "world_unavailable" &&
                blocked["lifecycleEpoch"] == 4 && blocked["error"] == "world_unavailable" &&
                lookupsAfterStaleWork == baselineLookups,
            "a suspended policy refuses inspect and old queued apply without actor lookup");
    Require(latest["lifecycleEpoch"] == 5 && latest["error"] == "world_unavailable" &&
                afterEarlier["lifecycleEpoch"] == 5 && afterEarlier["error"] == "world_unavailable",
            "the later notification invalidates on entry and earlier success cannot activate its epoch");
    Require(sample(3, nextNonce)["error"] == "timed_action_world_unavailable" &&
                inspect(snapshot)["sample"]["lifecycleEpoch"] == 5 &&
                !reader.HasActiveWorld(3) && reader.HasActiveWorld(5) &&
                pipe.Call([] { return nativeWrites; }) == std::vector{pulsed, original},
            "the new world admits its own snapshot and no stale writes, even with the same actor identity");
    Require(action.Accept(exampleActor.reference, nextNonce), "new epoch admits its own pulse");
    const auto newPulseDeadline = Clock::now() + 3s;
    auto request = snapshot;
    request["operationNonce"] = std::string(nextNonce);
    Json newPulse;
    do {
        newPulse = inspect(request);
        if (newPulse["timing"]["status"] == "completed") {
            break;
        }
        std::this_thread::sleep_for(5ms);
    } while (Clock::now() < newPulseDeadline);
    Require(newPulse["timing"]["status"] == "completed" && newPulse["timing"]["lifecycleEpoch"] == 5 &&
                pipe.Call([] { return nativeWrites; }) == std::vector{pulsed, original, pulsed, original},
            "the new epoch completes one apply and reset on its observed actor");

    notify(Message::kPreLoadGame);
    Require(!action.Accept(exampleActor.reference, nonce), "pre-load immediately fences new requests");
    notify(Message::kPostLoadGame);
    const auto failed = capabilities();
    Require(failed["lifecycleEpoch"] == 7 && failed["error"] == "world_unavailable" &&
                inspect(snapshot)["error"] == "world_unavailable" && !reader.HasActiveWorld(7),
            "a failed PostLoad never activates its epoch");
}

void CheckRefusedResetAndWriteFence()
{
    using Message = SKSE::MessagingInterface;
    TaskPipe pipe;
    TestProvider reader(pipe.Interface());
    testProvider = &reader;
    GamePulse action(TestTaskThread, TestActiveWorld, {TestIdentify, TestRead, TestWrite});
    NativeTimedPolicy::action = &action;
    std::atomic_uint submissions{};
    action.Initialize([&](Clock::time_point, GamePulse::Work act, GamePulse::Work refuse) {
        if (++submissions == 2) {
            refuse();
        } else {
            pipe.Interface()->AddTask(std::move(act));
        }
        return true;
    });
    Message::Message loaded{"SKSE", Message::kNewGame, 0, nullptr};
    Message::Message data{"SKSE", Message::kDataLoaded, 0, nullptr};
    reader.OnMessage(&loaded);
    reader.OnMessage(&data);

    const auto sample = [&](std::uint64_t epoch, std::string_view requested = "") {
        Json reply = {{"lifecycleEpoch", epoch}, {"process", {{"pid", 100}, {"createdFileTime100ns", 12345}}}};
        const auto* error = action.Sample(reply, exampleActor.reference, requested);
        if (error) {
            reply["error"] = error;
        }
        return reply;
    };
    Require(pipe.Call([&] {
        nativeWrites.clear();
        return sample(1)["timing"]["status"] == "idle";
    }), "could not take baseline before induced reset refusal");
    Require(action.Accept(exampleActor.reference, nonce), "could not queue original pulse");
    const auto deadline = Clock::now() + 3s;
    while (!pipe.Call([] { return nativeWrites.size() >= 2; }) && Clock::now() < deadline) {
        std::this_thread::sleep_for(5ms);
    }
    Require(submissions == 3 && pipe.Call([&] {
        return nativeWrites == std::vector{pulsed, original} && sample(1, nonce)["timing"]["status"] == "refused";
    }), "reset refusal failed to restore the owned value once without reporting successful edges");

    Message::Message next{"SKSE", Message::kPostLoadGame, 0, reinterpret_cast<void*>(1)};
    reader.OnMessage(&next);
    Require(pipe.Call([&] {
        if (sample(2)["timing"]["status"] != "idle") {
            return false;
        }
        closeFenceOnRead = true;
        nativeWrites.clear();
        return true;
    }), "could not arrange the late lifecycle fence");
    Require(action.Accept(exampleActor.reference, nextNonce), "could not queue operation before the lifecycle fence");
    Require(pipe.Call([] {
        const bool fencedBeforeWrite = !testFenceActive && nativeWrites.empty();
        closeFenceOnRead = false;
        testFenceActive = true;
        return fencedBeforeWrite;
    }), "actor read invalidated the epoch but the stale write still proceeded");
}
}

int main()
{
    try {
        CheckCompletedPulse();
        CheckAdmissionAndFailedWakeup();
        CheckActorReplacementAndExternalWrite();
        CheckWorldTransition();
        CheckUnverifiedNativeWrite();
        CheckReadOnlyInitialWorld();
        CheckNativeAdapterQueue();
        CheckRefusedResetAndWriteFence();
        std::cout << "Passed native pulse groups including refused reset compensation and the final lifecycle fence.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
