#pragma once

namespace inventory_focus {

enum class Probe {
    missingPath,
    invalidPath,
    notArray,
    missingGroup,
    unsupportedValue,
    differentObject,
    itemList
};

// A read path that cannot resolve the variable may be corroborated. An
// observed incompatible value is evidence against readiness.
constexpr bool MatchesItemList(Probe compound, Probe segmented) noexcept {
    return (compound == Probe::itemList && (segmented == Probe::itemList || segmented == Probe::missingPath)) ||
           (compound == Probe::missingPath && segmented == Probe::itemList);
}

}
