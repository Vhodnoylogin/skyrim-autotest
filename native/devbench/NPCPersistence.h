#pragma once
#include <cstdint>
#include <limits>
#include <SKSE/SKSE.h>
namespace dvb { class ToolRegistry; namespace NPCPersistence {
namespace detail {
enum class LifecycleChange { none, beginLoad, newGame, loaded, failedLoad };
// The SKSE load result is the pointer VALUE (0/1), never a pointed-to bool.
// Pure state transition shared with the offline regression. No engine access.
[[nodiscard]] inline LifecycleChange ApplyLifecycle(const SKSE::MessagingInterface::Message* message,
    std::uint64_t& generation, bool& loading) noexcept {
    if (!message) return LifecycleChange::none;
    const auto type=message->type;
    if (type!=SKSE::MessagingInterface::kPreLoadGame && type!=SKSE::MessagingInterface::kNewGame &&
        type!=SKSE::MessagingInterface::kPostLoadGame) return LifecycleChange::none;
    if (generation==std::numeric_limits<std::uint64_t>::max()) {
        loading=true;
        return LifecycleChange::failedLoad;
    }
    if (type==SKSE::MessagingInterface::kPreLoadGame) {
        ++generation;loading=true;return LifecycleChange::beginLoad;
    }
    if (type==SKSE::MessagingInterface::kNewGame) {
        ++generation;loading=false;return LifecycleChange::newGame;
    }
    if (message->data==nullptr) {
        ++generation;loading=true;return LifecycleChange::failedLoad;
    }
    loading=false;return LifecycleChange::loaded;
}
}
void Initialize();
void Register(ToolRegistry&);
void OnSKSEMessage(SKSE::MessagingInterface::Message*);
} }
