#pragma once

#include <chrono>
#include <cstdint>
#include <string>
#include <string_view>

namespace autotest::timed_example {
using Clock = std::chrono::steady_clock;

struct ActorIdentity {
    std::uint32_t reference = 0;
    std::uint32_t base = 0;
    std::uint32_t runtimeHandle = 0;

    bool operator==(const ActorIdentity&) const = default;
};

enum class Phase { idle, pending, completed, refused };

struct Receipt {
    ActorIdentity actor;
    std::string nonce;
    std::uint64_t epoch = 0;
    Clock::time_point applied;
    Clock::time_point reset;
};

inline bool ValidNonce(std::string_view value)
{
    return value.size() == 32 && value.find_first_not_of("0123456789abcdef") == std::string_view::npos;
}

// Called on one engine thread. The adapter uses an off-thread timer only to
// enqueue Finish, and verifies identity and the actual value in all I/O.
class Pulse {
public:
    static constexpr float originalAlpha = 1.0F;
    static constexpr float pulseAlpha = 0.5F;
    static constexpr auto hold = std::chrono::milliseconds(120);

    [[nodiscard]] Phase phase() const { return phase_; }
    [[nodiscard]] const Receipt& receipt() const { return receipt_; }
    [[nodiscard]] Clock::time_point Due() const { return receipt_.applied + hold; }
    [[nodiscard]] bool HasUnrestoredValue() const { return outstanding_; }

    void Transition(std::uint64_t epoch, bool active, auto&& read, auto&& write)
    {
        Cancel(read, write);
        ResetWorld(epoch, active);
    }

    // A new lifecycle epoch cannot read or restore a previous world's actor.
    void EnterWorld(std::uint64_t epoch) { ResetWorld(epoch, true); }

    void Baseline(ActorIdentity actor, float alpha, Clock::time_point now)
    {
        if (active_ && phase_ == Phase::idle) {
            baseline_ = alpha == originalAlpha ? actor : ActorIdentity{};
            baselineAt_ = now;
        }
    }

    bool Start(ActorIdentity actor, std::string_view nonce, auto&& read, auto&& write, auto&& schedule, auto&& now)
    {
        if (!active_ || phase_ != Phase::idle) {
            return false;
        }
        if (!ValidNonce(nonce) || !actor.reference || !actor.base || !actor.runtimeHandle || actor != baseline_ ||
            now() <= baselineAt_ || read(actor) != originalAlpha) {
            phase_ = Phase::refused;
            return false;
        }
        receipt_ = {actor, std::string(nonce), epoch_, {}, {}};
        phase_ = Phase::pending;
        if (!write(actor, pulseAlpha)) {
            outstanding_ = read(actor) == pulseAlpha;
            Cancel(read, write);
            return false;
        }
        outstanding_ = true;
        receipt_.applied = now();
        if (!schedule(epoch_, Due())) {
            Cancel(read, write);
            return false;
        }
        return true;
    }

    void Finish(std::uint64_t epoch, auto&& read, auto&& write, auto&& now)
    {
        if (phase_ != Phase::pending || epoch != epoch_ || now() < Due()) {
            return;
        }
        if (!Restore(read, write)) {
            phase_ = Phase::refused;
            return;
        }
        receipt_.reset = now();
        phase_ = receipt_.reset >= Due() ? Phase::completed : Phase::refused;
    }

    void Cancel(auto&& read, auto&& write)
    {
        if (outstanding_) {
            Restore(read, write);
        }
        if (phase_ == Phase::pending || phase_ == Phase::idle) {
            phase_ = Phase::refused;
        }
    }

private:
    void ResetWorld(std::uint64_t epoch, bool active)
    {
        epoch_ = epoch;
        active_ = active;
        phase_ = Phase::idle;
        baseline_ = {};
        baselineAt_ = {};
        receipt_ = {};
        outstanding_ = false;
    }

    bool Restore(auto&& read, auto&& write)
    {
        const auto current = read(receipt_.actor);
        if (!current) {
            return false;
        }
        if (*current != pulseAlpha) {
            outstanding_ = false;
            return false;
        }
        outstanding_ = !write(receipt_.actor, originalAlpha);
        return !outstanding_;
    }

    std::uint64_t epoch_ = 0;
    bool active_ = false;
    Phase phase_ = Phase::idle;
    ActorIdentity baseline_;
    Clock::time_point baselineAt_;
    Receipt receipt_;
    bool outstanding_ = false;
};
}
