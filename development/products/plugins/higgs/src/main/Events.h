#pragma once
#include <array>
#include <atomic>
#include <cstdint>
#include <mutex>

// No game objects or owning handles in the history. Sequence numbers are scoped to one lifecycle epoch.
namespace higgs_observation {
using Id = std::uint32_t;
using Tick = std::uint64_t;
enum class Kind { grabbed, dropped, containerChanged };
struct Identity {
    Id ref{}, handle{}, base{};
    bool exact() const { return ref && handle && base; }
};
struct Event {
    Kind kind{};
    Id frame{};
    Tick ns{};
    Identity object{};
    bool left{};
    Id from{}, to{};
    std::int32_t count{};
    Id unique{};
};
struct History {
    static constexpr std::size_t capacity=64;
    std::array<Event,capacity> ring{};
    Tick epoch{}, last{}, invalid{};
    Tick oldest() const { return last>capacity ? last-capacity : 0; } // exclusive lower bound
    const Event& at(Tick seq) const { return ring[(seq-1)%capacity]; }

    void add(const Event& e) {
        if (!e.frame || (e.kind!=Kind::containerChanged && !e.object.exact())) ++invalid;
        ring[last++%capacity]=e;
    }
};
class Recorder {
    std::mutex mutex;
    std::atomic<Tick> current{};
    History data{};
public:
    Tick epoch() const { return current.load(std::memory_order_acquire); }

    // A transition disarms all callbacks until the first sample in the next owned world.
    Tick arm(Tick epoch) {
        std::lock_guard lock(mutex);
        if (!epoch || epoch!=data.epoch) {
            current.store(0,std::memory_order_release);
            data={};
            data.epoch=epoch;
            current.store(epoch,std::memory_order_release);
        }
        return data.last;
    }
    void record(Tick epoch,const Event& event) {
        std::lock_guard lock(mutex);
        if (epoch && epoch==data.epoch) data.add(event);
    }
    History snapshot() {
        std::lock_guard lock(mutex);
        return data;
    }
};
}
