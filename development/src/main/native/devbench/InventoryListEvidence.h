#pragma once

#include <optional>

namespace inventory_list {

enum class Timer { absent, present, unknown };
enum class State { idle, updateOnly, pending, unavailable };

struct Readings {
    std::optional<bool> invalidate;
    std::optional<bool> update;
    std::optional<bool> suspended;
    Timer invalidateTimer{Timer::unknown};
    Timer updateTimer{Timer::unknown};
};

constexpr State Classify(const Readings& list) {
    if (list.invalidate == true || list.invalidateTimer == Timer::present || list.updateTimer == Timer::present) {
        return State::pending;
    }
    if (list.invalidate != false || !list.update.has_value() || list.suspended != false ||
        list.invalidateTimer != Timer::absent || list.updateTimer != Timer::absent) {
        return State::unavailable;
    }
    return *list.update ? State::updateOnly : State::idle;
}

constexpr bool CanCoalesce(State category, State items, bool exactAssets, bool categoryAndFilterAgree,
                           bool rawRowsMatch, bool visibleBindings) {
    return category == State::idle && items == State::updateOnly && exactAssets && categoryAndFilterAgree &&
           rawRowsMatch && visibleBindings;
}

}
