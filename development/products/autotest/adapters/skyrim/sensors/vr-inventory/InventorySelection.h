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

// A controller binding must be unique, unmodified, and unlinked in its context.
class UniqueBindingCheck
{
public:
    explicit constexpr UniqueBindingCheck(std::uint16_t expectedKey) noexcept : expectedKey_(expectedKey) {}

    constexpr void Observe(bool expectedEvent, std::uint16_t key, std::uint16_t modifier, bool linked) noexcept
    {
        if (expectedEvent) {
            valid_ = valid_ && !found_ && key == expectedKey_ &&
                (modifier == 0 || modifier == 0xffff) && !linked;
            found_ = true;
        } else if (key == expectedKey_) {
            valid_ = false;
        }
    }

    [[nodiscard]] constexpr bool Matches() const noexcept { return found_ && valid_; }

private:
    std::uint16_t expectedKey_;
    bool found_{};
    bool valid_{true};
};

inline bool BeforeDeadline(std::chrono::steady_clock::time_point now,
                           std::chrono::steady_clock::time_point expiry)
{
    return now < expiry;
}
}
