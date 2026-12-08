#include <InventorySelection.h>

#include <initializer_list>
#include <limits>

int main()
{
    using namespace autotest::vr_inventory;
    for (double index : {-1., .5, 3., 2147483648., std::numeric_limits<double>::quiet_NaN(),
                         std::numeric_limits<double>::infinity()}) {
        if (SelectedIndex(index, 3)) {
            return 1;
        }
    }
    if (SelectedIndex(0, 0) || SelectedIndex(0, 3) != 0 || SelectedIndex(2, 3) != 2 ||
        SelectedIndex(2147483648., 2147483650ull)) {
        return 2;
    }
    const auto before = std::chrono::steady_clock::time_point{};
    const auto deadline = before + std::chrono::milliseconds{1};
    if (!BeforeDeadline(before, deadline) || BeforeDeadline(deadline, deadline) ||
        BeforeDeadline(deadline + std::chrono::milliseconds{1}, deadline)) {
        return 3;
    }
    for (const std::uint16_t modifier : {0, 0xffff}) {
        EquipBindingCheck primary;
        primary.Observe(false, 0x20, 0, false);
        if (primary.Matches()) {
            return 4;
        }
        primary.Observe(true, 0x21, modifier, false);
        if (!primary.Matches()) {
            return 5;
        }
    }
    EquipBindingCheck duplicate;
    duplicate.Observe(true, 0x21, 0, false);
    duplicate.Observe(true, 0x21, 0xffff, false);
    EquipBindingCheck otherEvent;
    otherEvent.Observe(false, 0x21, 0, false);
    otherEvent.Observe(true, 0x21, 0, false);
    EquipBindingCheck wrongKey;
    wrongKey.Observe(true, 0x20, 0, false);
    EquipBindingCheck modified;
    modified.Observe(true, 0x21, 1, false);
    EquipBindingCheck linked;
    linked.Observe(true, 0x21, 0, true);
    if (duplicate.Matches() || otherEvent.Matches() || wrongKey.Matches() || modified.Matches() ||
        linked.Matches()) {
        return 6;
    }
    return 0;
}
