// A bounded, reversible actor-alpha example for the public test extension ABI.
#include "../observation/OwnedSnapshotProvider.h"
#include "../observation/VRInitialWorld.h"
#include "../observation/SEDirectPump.h"
#include "../observation/EngineRuntime.h"
#include "OwnedTimedActionState.h"

#include <algorithm>
#include <cmath>
#include <format>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>

SKSEPluginInfo(
    .Version = {1, 0, 0, 0},
    .Name = "AutotestTimedActionExample",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = SKSE::VersionIndependence::AddressLibrary
)

namespace {
using autotest::observation::Json;
using namespace autotest::timed_example;

constexpr RE::FormID fixtureBase = 0x00013475;
constexpr RE::FormID qasmoke = 0x00032AE7;

bool DynamicReference(std::uint32_t reference)
{
    return (reference & 0xff000000) == 0xff000000;
}

std::optional<ActorIdentity> Identify(RE::Actor& actor, const RE::TESObjectCELL* requiredPlayerCell = nullptr)
{
    const auto* cell = actor.GetParentCell();
    const auto* base = actor.GetActorBase();
    if (!DynamicReference(actor.GetFormID()) || !base || base->GetFormID() != fixtureBase ||
        !cell || cell->GetFormID() != qasmoke || !cell->IsInteriorCell() ||
        (requiredPlayerCell && requiredPlayerCell != cell) ||
        actor.IsDeleted() || actor.IsDisabled() || !actor.Is3DLoaded()) {
        return std::nullopt;
    }
    const auto handle = actor.GetHandle().native_handle();
    if (!handle) {
        return std::nullopt;
    }
    return ActorIdentity{actor.GetFormID(), base->GetFormID(), handle};
}

std::optional<ActorIdentity> IdentifyForAction(std::uint32_t reference, bool requireAlive)
{
    auto* actor = RE::TESForm::LookupByID<RE::Actor>(reference);
    const auto* player = RE::PlayerCharacter::GetSingleton();
    const auto* cell = player ? player->GetParentCell() : nullptr;
    return actor && cell && (!requireAlive || !actor->IsDead()) ? Identify(*actor, cell) : std::nullopt;
}

RE::Actor* Reacquire(const ActorIdentity& expected)
{
    auto* actor = RE::TESForm::LookupByID<RE::Actor>(expected.reference);
    const auto* player = RE::PlayerCharacter::GetSingleton();
    const auto* cell = player ? player->GetParentCell() : nullptr;
    return actor && cell && Identify(*actor, cell) == expected ? actor : nullptr;
}

std::optional<float> Read(const ActorIdentity& expected)
{
    auto* actor = Reacquire(expected);
    if (actor) {
        const auto alpha = actor->GetAlpha();
        if (std::isfinite(alpha)) {
            return alpha;
        }
    }
    return std::nullopt;
}

using WritePermission = std::function<bool()>;

bool Write(const ActorIdentity& expected, float value, const WritePermission& permitted)
{
    auto* actor = Reacquire(expected);
    if (!actor || !permitted()) {
        return false;
    }
    actor->SetAlpha(value);
    return permitted() && Read(expected) == value;
}

Json Identity(const ActorIdentity& actor)
{
    return {{"reference", std::format("0x{:08X}", actor.reference)},
            {"base", std::format("0x{:08X}", actor.base)}, {"runtimeHandle", actor.runtimeHandle}};
}

std::int64_t Nanoseconds(Clock::time_point time)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count();
}

class GamePulse {
public:
    using Work = std::function<void()>;
    using Submit = std::function<bool(Clock::time_point, Work, Work)>;

    struct ActorAccess {
        std::optional<ActorIdentity> (*identify)(std::uint32_t, bool);
        std::optional<float> (*read)(const ActorIdentity&);
        bool (*write)(const ActorIdentity&, float, const WritePermission&);
    };

    GamePulse(bool (*onTaskThread)() noexcept, bool (*hasActiveWorld)(std::uint64_t) noexcept,
              ActorAccess access = {IdentifyForAction, Read, Write}) :
        onTaskThread_(onTaskThread), hasActiveWorld_(hasActiveWorld), access_(access) {}

    void Initialize(Submit submit) { submit_ = std::move(submit); }

    // The VM only hands off the immutable reference ID and operation nonce.
    // The game owner resolves the reference and performs both effect edges.
    bool Accept(std::uint32_t reference, std::string_view nonce)
    {
        if (!submit_ || !DynamicReference(reference) || !ValidNonce(nonce)) {
            return false;
        }
        std::uint64_t epoch;
        {
            std::scoped_lock lock(mutex_);
            if (cancelled_ || claimed_ || !CurrentPulseEpoch(worldEpoch_)) {
                return false;
            }
            epoch = worldEpoch_;
            claimed_ = true;
        }
        const auto deadline = Clock::now() + edgeBudget;
        try {
            return Post(epoch, deadline, [this, epoch, reference, nonce = std::string(nonce), deadline] {
                Apply(epoch, reference, nonce, deadline);
            });
        } catch (...) {
            CancelEpoch(epoch);
            return false;
        }
    }

    void Transition(std::uint64_t epoch, bool loaded, std::uint32_t event)
    {
        std::scoped_lock lock(mutex_);
        const bool preLoad = event == SKSE::MessagingInterface::kPreLoadGame;
        const bool canRestore = preLoad && onTaskThread_() && worldActive_ && pulseEpoch_ == worldEpoch_;
        // A messaging callback need not own the game thread. No old-world I/O
        // is deferred across this boundary. The first new snapshot rebinds Pulse.
        worldEpoch_ = epoch;
        worldActive_ = loaded;
        claimed_ = false;
        cancelled_ = false;
        compensationClaimed_ = false;
        // The synchronous PreLoad callback may restore its previous actor before
        // transfer. Deferred work always needs the still-active native epoch.
        if (canRestore) {
            pulse_.Cancel(access_.read, [this](const auto& actor, float alpha) {
                return access_.write(actor, alpha, onTaskThread_);
            });
        }
        if (pulse_.HasUnrestoredValue()) {
            OutputDebugStringA("Autotest timed action: world changed without verified alpha restoration.\n");
        }
    }

    void OnSave()
    {
        std::uint64_t epoch;
        {
            std::scoped_lock lock(mutex_);
            if (!worldActive_) {
                return;
            }
            epoch = worldEpoch_;
            cancelled_ = true;
            if (!CurrentPulseEpoch(epoch)) {
                return;
            }
            if (onTaskThread_()) {
                RestoreUncompleted(epoch, Clock::now() + edgeBudget);
                return;
            }
        }
        ScheduleCompensation(epoch);
    }

    const char* Sample(Json& reply, std::uint32_t reference, std::string_view nonce)
    {
        const auto epoch = reply.at("lifecycleEpoch").get<std::uint64_t>();
        std::scoped_lock lock(mutex_);
        if (!onTaskThread_() || !worldActive_ || worldEpoch_ != epoch || !hasActiveWorld_(epoch)) {
            return "timed_action_world_unavailable";
        }
        if (pulseEpoch_ != epoch) {
            pulse_.EnterWorld(epoch);
            pulseEpoch_ = epoch;
        }
        const auto identity = access_.identify(reference, false);
        if (!identity) {
            return "timed_action_actor_unavailable";
        }
        const auto alpha = access_.read(*identity);
        if (!alpha) {
            return "timed_action_alpha_unavailable";
        }
        reply["actor"] = Identity(*identity);
        reply["actor"]["alpha"] = *alpha;
        if (cancelled_) {
            reply["timing"] = {{"status", "refused"}};
            return nullptr;
        }
        if (nonce.empty()) {
            if (!claimed_) {
                pulse_.Baseline(*identity, *alpha, Clock::now());
            }
            reply["timing"] = {{"status", "idle"}};
            return nullptr;
        }
        const auto& receipt = pulse_.receipt();
        if (pulse_.phase() == Phase::refused) {
            reply["timing"] = {{"status", "refused"}};
        } else if (receipt.actor != *identity || receipt.nonce != nonce || receipt.epoch != epoch) {
            reply["timing"] = {{"status", "unavailable"}};
        } else if (pulse_.phase() != Phase::completed) {
            reply["timing"] = {{"status", "pending"}};
        } else {
            const auto& process = reply.at("process");
            reply["timing"] = {
                {"schemaVersion", 1}, {"status", "completed"}, {"operationNonce", receipt.nonce},
                {"actor", Identity(receipt.actor)}, {"lifecycleEpoch", receipt.epoch}, {"clock", "steady_clock"},
                {"sessionId", std::format("{}:{}", process.at("pid").get<DWORD>(),
                                          process.at("createdFileTime100ns").get<std::uint64_t>())},
                {"edges", Json::array({
                    {{"kind", "applied"}, {"sequence", 1}, {"producerMonotonicNs", Nanoseconds(receipt.applied)}},
                    {{"kind", "reset"}, {"sequence", 2}, {"producerMonotonicNs", Nanoseconds(receipt.reset)}}
                })}
            };
        }
        return nullptr;
    }

private:
    static constexpr auto edgeBudget = std::chrono::milliseconds(650);

    struct Timer {
        GamePulse* owner;
        std::uint64_t epoch;
        bool allowRearm;
    };

    bool CurrentPulseEpoch(std::uint64_t epoch) const
    {
        // The observation provider can fence the epoch before the notification
        // thread enters this mutex. Queued mutations share that fence.
        return worldActive_ && worldEpoch_ == epoch && pulseEpoch_ == epoch && hasActiveWorld_(epoch);
    }

    void CancelEpoch(std::uint64_t epoch)
    {
        std::scoped_lock lock(mutex_);
        if (CurrentPulseEpoch(epoch)) {
            cancelled_ = true;
        }
    }

    bool Post(std::uint64_t epoch, Clock::time_point deadline, Work edge, Work refuse = {})
    {
        if (!refuse) {
            refuse = [this, epoch] { CancelEpoch(epoch); };
        }
        if (submit_(deadline, std::move(edge), refuse)) {
            return true;
        }
        refuse();
        return false;
    }

    bool HasWriteAuthority(std::uint64_t epoch, Clock::time_point deadline) const
    {
        return onTaskThread_() && Clock::now() < deadline && CurrentPulseEpoch(epoch);
    }

    auto ReadAt(std::uint64_t epoch, Clock::time_point deadline) const
    {
        return [this, epoch, deadline](const ActorIdentity& actor) -> std::optional<float> {
            return HasWriteAuthority(epoch, deadline) ? access_.read(actor) : std::nullopt;
        };
    }

    auto WriteAt(std::uint64_t epoch, Clock::time_point deadline) const
    {
        return [this, epoch, deadline](const ActorIdentity& actor, float alpha) {
            const auto permitted = [this, epoch, deadline] { return HasWriteAuthority(epoch, deadline); };
            return permitted() && access_.write(actor, alpha, permitted);
        };
    }

    void RestoreUncompleted(std::uint64_t epoch, Clock::time_point deadline)
    {
        if (HasWriteAuthority(epoch, deadline)) {
            pulse_.Cancel(ReadAt(epoch, deadline), WriteAt(epoch, deadline));
        }
    }

    void ScheduleCompensation(std::uint64_t epoch) noexcept
    {
        try {
            {
                std::scoped_lock lock(mutex_);
                if (!CurrentPulseEpoch(epoch)) {
                    return;
                }
                cancelled_ = true;
                if (compensationClaimed_ || !pulse_.HasUnrestoredValue()) {
                    return;
                }
                compensationClaimed_ = true;
            }
            const auto deadline = Clock::now() + edgeBudget;
            Post(epoch, deadline, [this, epoch, deadline] {
                std::scoped_lock lock(mutex_);
                RestoreUncompleted(epoch, deadline);
            });
        } catch (...) {
            OutputDebugStringA("Autotest timed action: could not queue compensation.\n");
        }
    }

    void Apply(std::uint64_t epoch, std::uint32_t reference, std::string_view nonce, Clock::time_point deadline)
    {
        std::scoped_lock lock(mutex_);
        if (!HasWriteAuthority(epoch, deadline) || cancelled_) {
            return;
        }
        if (const auto identity = access_.identify(reference, true)) {
            try {
                pulse_.Start(*identity, nonce, ReadAt(epoch, deadline), WriteAt(epoch, deadline),
                             [this](auto owner, auto due) { return Arm(owner, due, true); }, Clock::now);
                return;
            } catch (...) {
                // A failed native transition must not emit a completed receipt.
            }
        }
        RestoreUncompleted(epoch, deadline);
    }

    bool Arm(std::uint64_t epoch, Clock::time_point due, bool allowRearm)
    {
        auto context = std::make_unique<Timer>(Timer{this, epoch, allowRearm});
        const auto timer = CreateThreadpoolTimer(OnTimer, context.get(), nullptr);
        if (!timer) {
            return false;
        }
        // Win32 relative deadlines are negative 100 ns counts. Round up so a
        // low-resolution timer cannot shorten the engine-observed hold.
        using Tick = std::chrono::duration<std::int64_t, std::ratio<1, 10'000'000>>;
        const auto ticks = std::max<std::int64_t>(1, std::chrono::ceil<Tick>(due - Clock::now()).count());
        const auto relative = static_cast<std::uint64_t>(-ticks);
        FILETIME delay{static_cast<DWORD>(relative), static_cast<DWORD>(relative >> 32)};
        context.release();
        SetThreadpoolTimer(timer, &delay, 0, 0);
        return true;
    }

    static void CALLBACK OnTimer(PTP_CALLBACK_INSTANCE, void* raw, PTP_TIMER timer)
    {
        const std::unique_ptr<Timer> context(static_cast<Timer*>(raw));
        // One shot. Windows releases the timer after this callback returns.
        CloseThreadpoolTimer(timer);
        auto* owner = context->owner;
        auto epoch = context->epoch;
        {
            std::scoped_lock lock(owner->mutex_);
            if (!owner->CurrentPulseEpoch(epoch) || !owner->pulse_.HasUnrestoredValue()) {
                return;
            }
        }
        const auto deadline = Clock::now() + edgeBudget;
        try {
            owner->Post(epoch, deadline, [owner, epoch, allow = context->allowRearm, deadline] {
                owner->Finish(epoch, allow, deadline);
            }, [owner, epoch] { owner->ScheduleCompensation(epoch); });
        } catch (...) {
            owner->ScheduleCompensation(epoch);
            OutputDebugStringA("Autotest timed action: could not queue engine reset.\n");
        }
    }

    void Finish(std::uint64_t epoch, bool allowRearm, Clock::time_point deadline)
    {
        std::scoped_lock lock(mutex_);
        if (!HasWriteAuthority(epoch, deadline)) {
            return;
        }
        try {
            if (cancelled_) {
                RestoreUncompleted(epoch, deadline);
            } else if (pulse_.phase() == Phase::pending && Clock::now() < pulse_.Due()) {
                if (!allowRearm || !Arm(epoch, pulse_.Due(), false)) {
                    RestoreUncompleted(epoch, deadline);
                }
            } else {
                pulse_.Finish(epoch, ReadAt(epoch, deadline), WriteAt(epoch, deadline), Clock::now);
            }
        } catch (...) {
            RestoreUncompleted(epoch, deadline);
        }
    }

    Submit submit_;
    bool (*onTaskThread_)() noexcept;
    bool (*hasActiveWorld_)(std::uint64_t) noexcept;
    ActorAccess access_;
    std::mutex mutex_;
    std::uint64_t worldEpoch_ = 0;
    std::uint64_t pulseEpoch_ = 0;
    bool worldActive_ = false;
    bool claimed_ = false;
    bool cancelled_ = false;
    bool compensationClaimed_ = false;
    Pulse pulse_;
};

bool IsTimedTaskThread() noexcept;
bool HasTimedActiveWorld(std::uint64_t epoch) noexcept;
GamePulse timedAction(IsTimedTaskThread, HasTimedActiveWorld);

using autotest::observation::SEDirectPump;
using autotest::observation::SEWindowCensus;
using autotest::observation::VRDirectPump;

// The timed provider's reads and edges share one bounded queue for the exact
// pump. This avoids mistaking its own in-flight write for a foreign import.
std::timed_mutex timedTransport;

template <class Pump>
const char* ReadTimed(const SEWindowCensus& window, Clock::time_point deadline,
                     SEDirectPump::Sample sample, SEDirectPump::Wait wait)
{
    std::unique_lock lock(timedTransport, std::defer_lock);
    if (!lock.try_lock_until(deadline)) {
        return "timed_pump_deadline_elapsed";
    }
    return Pump::Run(window, deadline, std::move(sample), std::move(wait));
}

struct ExampleTiming : autotest::observation::VRInitialWorld {
    static constexpr auto RunPump = &ReadTimed<SEDirectPump>;
    static constexpr auto RunVRPump = &ReadTimed<VRDirectPump>;
    static constexpr auto AcceptsVRPumpCaller = &VRDirectPump::AcceptsCaller;
    static constexpr auto kind = "autotest_example_timing";
    static constexpr auto version = "1.0.0";
    static constexpr auto descriptor = R"json({
        "description": "Read one exact disposable QASmoke actor and its producer action receipt.",
        "readOnly": true,
        "inputSchema": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "action"],
            "properties": {
                "kind": {"const": "autotest_example_timing"},
                "action": {"enum": ["snapshot", "capabilities"]},
                "timeoutMs": {"type": "integer", "minimum": 100, "maximum": 3000},
                "requestNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                "targetFormId": {"type": "integer", "minimum": 1, "maximum": 4294967295},
                "operationNonce": {"type": "string", "pattern": "^[0-9a-f]{32}$"}
            }
        }
    })json";

    static void Describe(Json& reply) { reply["producerTimingContract"] = "owned-producer-edges-v1"; }

    static std::uint32_t ParseTarget(const Json& value)
    {
        if (!value.is_number_integer()) {
            return 0;
        }
        const auto form = value.get<std::uint64_t>();
        return form <= 0xffffffff && DynamicReference(static_cast<std::uint32_t>(form)) ?
                   static_cast<std::uint32_t>(form) : 0;
    }

    static const char* Sample(Json& reply, std::uint32_t target, std::string_view nonce)
    {
        return timedAction.Sample(reply, target, nonce);
    }

    static void OnTransition(std::uint64_t epoch, bool loaded, std::uint32_t event)
    {
        timedAction.Transition(epoch, loaded, event);
    }
};

autotest::observation::Provider<ExampleTiming> provider;

bool IsTimedTaskThread() noexcept { return provider.IsTaskThread(); }
bool HasTimedActiveWorld(std::uint64_t epoch) noexcept { return provider.HasActiveWorld(epoch); }

struct QueuedEdge {
    Clock::time_point deadline;
    GamePulse::Work act;
    GamePulse::Work refuse;
};

const char* DispatchEdge(const QueuedEdge& edge)
{
    std::unique_lock lock(timedTransport, std::defer_lock);
    if (!lock.try_lock_until(edge.deadline)) {
        return "timed_pump_deadline_elapsed";
    }
    const auto window = provider.AnchoredGameWindow();
    if (!window.window) {
        return "timed_pump_window_unavailable";
    }
    const auto callback = [window, deadline = edge.deadline, act = edge.act](std::uintptr_t) {
        const auto current = provider.AnchoredGameWindow();
        if (current.window != window.window || current.thread != window.thread ||
            !provider.IsTaskThread() || Clock::now() >= deadline) {
            throw std::runtime_error("timed action lost its game owner");
        }
        act();
    };
    return REL::Module::IsVR() ? VRDirectPump::RunAfterRestore(window, edge.deadline, callback)
                               : SEDirectPump::RunAfterRestore(window, edge.deadline, callback);
}

void CALLBACK RunQueuedEdge(PTP_CALLBACK_INSTANCE, void* raw) noexcept
{
    const std::unique_ptr<QueuedEdge> edge(static_cast<QueuedEdge*>(raw));
    const char* error = nullptr;
    try {
        error = DispatchEdge(*edge);
    } catch (...) {
        error = "timed_action_dispatch_failed";
    }
    if (error) {
        // Do not requeue an operation after a timeout or a claimed callback.
        try {
            edge->refuse();
            OutputDebugStringA(error);
        } catch (...) {
            OutputDebugStringA("Autotest timed action: failure could not be recorded.\n");
        }
    }
}

bool QueueEdge(Clock::time_point deadline, GamePulse::Work act, GamePulse::Work refuse)
{
    auto edge = std::make_unique<QueuedEdge>(QueuedEdge{deadline, std::move(act), std::move(refuse)});
    if (!TrySubmitThreadpoolCallback(RunQueuedEdge, edge.get(), nullptr)) {
        return false;
    }
    edge.release();
    return true;
}

bool StartPulse(RE::StaticFunctionTag*, RE::Actor* actor, RE::BSFixedString nonce)
{
    return actor && timedAction.Accept(actor->GetFormID(), nonce.c_str());
}

bool RegisterPapyrus(RE::BSScript::IVirtualMachine* vm)
{
    if (!vm) {
        return false;
    }
    vm->RegisterFunction("StartPulse", "AutotestTimedExample", StartPulse);
    return true;
}

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    if (message) {
        if (message->type == SKSE::MessagingInterface::kSaveGame) {
            timedAction.OnSave();
        }
        provider.OnMessage(message);
    }
}
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    if (autotest::observation::UnanchoredFlat(load)) return true;
    const auto anchors = autotest::observation::AnchoredRuntime(load);
    if ((!anchors.se && !anchors.vr) || !provider.Initialize(load, anchors.se, anchors.vr)) {
        return false;
    }
    timedAction.Initialize(QueueEdge);
    const auto* messaging = SKSE::GetMessagingInterface();
    const auto* papyrus = SKSE::GetPapyrusInterface();
    return messaging && papyrus && papyrus->Register(RegisterPapyrus) && messaging->RegisterListener(OnMessage);
}
