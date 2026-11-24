// Exercise the production pulse state with a fake engine clock, actor and wakeup.
#include "OwnedTimedActionState.h"

#include <chrono>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string_view>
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
}

int main()
{
    try {
        CheckCompletedPulse();
        CheckAdmissionAndFailedWakeup();
        CheckActorReplacementAndExternalWrite();
        CheckWorldTransition();
        CheckUnverifiedNativeWrite();
        std::cout << "Passed five native pulse-state groups with simulated engine time and actor writes.\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
