#pragma once

#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>

namespace autotest::vr_inventory
{
inline constexpr char Kind[] = "autotest_vr_inventory_selection";
inline constexpr char Contract[] = "autotest.vr.inventory-selection/1";
inline constexpr char Descriptor[] = R"json({
    "description":"Read the native selected InventoryMenu form in Skyrim VR",
    "readOnly":true,
    "inputSchema":{
        "type":"object",
        "required":["kind"],
        "additionalProperties":false,
        "properties":{"kind":{"const":"autotest_vr_inventory_selection"}}
    }
})json";

inline std::optional<std::size_t> SelectedIndex(double index, std::size_t items)
{
    if (!std::isfinite(index) || index < 0 || index > std::numeric_limits<std::int32_t>::max() ||
        std::trunc(index) != index) {
        return std::nullopt;
    }
    const auto value = static_cast<std::size_t>(index);
    return value < items ? std::optional{value} : std::nullopt;
}

inline bool BeforeDeadline(std::chrono::steady_clock::time_point now,
                           std::chrono::steady_clock::time_point expiry)
{
    return now < expiry;
}
}
