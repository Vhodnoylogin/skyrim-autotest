#pragma once

#include <atomic>
#include <cstdint>

namespace autotest::wait {
using Word = std::uint32_t;
enum State : Word { loading, idle, armed, started, finished, cancelled, rejected, fault, interrupted };
enum Request : Word { clear, arm, cancel };

// One writer per field. The launcher writes only request and budgetMs.
// A new sequence is issued by the game after a fresh idle handshake.
struct alignas(8) Page {
    Word version, pid;
    std::uint64_t birth;
    Word owner, request, budgetMs, sequence, state, startThread, stopThread;
};
static_assert(sizeof(Page) == 48);
static_assert(std::atomic_ref<Word>::is_always_lock_free);

struct Events {
    std::atomic<bool> listening{}, invalid{}, wasInterrupted{};
    std::atomic<Word> first{}, last{};

    void reset() noexcept
    {
        first = last = 0;
        invalid = false;
        wasInterrupted = false;
        listening = true;
    }

    void begin(Word tid) noexcept
    {
        if (listening && first.exchange(tid)) invalid = true;
    }

    void end(Word tid, bool stoppedEarly) noexcept
    {
        if (!listening) return;
        if (stoppedEarly) wasInterrupted = true;
        if (last.exchange(tid) || !first) invalid = true;
    }
};

// Only the window thread drives the state machine and owns the borrowed flag.
// A caller going away cannot unfreeze a native wait still in progress.
class Scope {
public:
    Events events;
    State state{idle};

    void step(Page& page, Word thread, bool& freeze, bool eligible, bool sleeping, std::uint64_t now) noexcept
    {
        const auto command = std::atomic_ref(page.request).load();
        eligible = eligible && thread && page.owner == thread;
        if (state == idle) {
            if (command != arm) return;
            page.sequence = ++sequence;
            page.startThread = page.stopThread = 0;
            const auto budget = std::atomic_ref(page.budgetMs).load();
            if (!eligible || freeze || sleeping || !budget || !sequence) {
                state = rejected;
            } else {
                deadline = now + budget;
                events.reset();
                freeze = true;
                state = armed;
            }
        } else if (state == armed || state == started) {
            const auto last = events.last.load();
            const auto first = events.first.load();
            const bool expired = now >= deadline;
            if (last && !sleeping) {
                events.listening = false;
                page.startThread = first;
                page.stopThread = last;
                const bool verified = first == thread && last == thread && !events.invalid &&
                                      freeze && eligible && !expired && command == arm;
                state = verified ? (events.wasInterrupted ? interrupted : finished) : fault;
            } else if (!freeze || (!sleeping && (expired || command != arm))) {
                events.listening = false;
                state = freeze && eligible && !expired && !first && !events.invalid && command == cancel
                        ? cancelled : fault;
            } else {
                if (!eligible || expired || command != arm || (first && first != thread)) events.invalid = true;
                if (first) state = started;
                publish(page);
                return;
            }
            freeze = false;
        } else if (command == clear) {
            state = idle;
        }
        publish(page);
    }

private:
    Word sequence{};
    std::uint64_t deadline{};

    void publish(Page& page) const noexcept
    {
        std::atomic_ref(page.state).store(state);
    }
};
}  // namespace autotest::wait
