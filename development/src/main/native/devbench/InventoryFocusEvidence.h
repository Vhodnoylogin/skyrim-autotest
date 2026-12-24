#pragma once

namespace inventory_focus {

enum class Probe {
    missingPath,
    invalidPath,
    notArray,
    missingGroup,
    unreadableGroup,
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

enum class Admission { refused, actualCache, logicalRoute };

struct RouteEvidence {
    bool pinnedMovie{};
    bool movieFocused{};
    bool registeredHandler{};
    bool itemPath{};
    bool searchInactive{};
};

constexpr Admission Admit(bool stableGroup, Probe logicalCompound, Probe logicalSegmented,
                           Probe actualCompound, Probe actualSegmented, const RouteEvidence& route) noexcept {
    if (!stableGroup || !MatchesItemList(logicalCompound, logicalSegmented)) {
        return Admission::refused;
    }
    if (MatchesItemList(actualCompound, actualSegmented)) {
        return Admission::actualCache;
    }
    if (logicalCompound == Probe::itemList && logicalSegmented == Probe::itemList &&
        actualCompound == Probe::missingGroup && actualSegmented == Probe::missingGroup &&
        route.pinnedMovie && route.movieFocused && route.registeredHandler && route.itemPath && route.searchInactive) {
        return Admission::logicalRoute;
    }
    return Admission::refused;
}

}
