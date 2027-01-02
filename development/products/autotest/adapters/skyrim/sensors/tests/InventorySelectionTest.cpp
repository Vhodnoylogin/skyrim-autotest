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
    for (const std::uint16_t key : {1, 0x21}) {
        const std::uint16_t otherKey = key == 1 ? 0x21 : 1;
        for (const std::uint16_t modifier : {0, 0xffff}) {
            UniqueBindingCheck primary{key};
            primary.Observe(false, otherKey, 0, false);
            if (primary.Matches()) {
                return 4;
            }
            primary.Observe(true, key, modifier, false);
            if (!primary.Matches()) {
                return 5;
            }
        }
        UniqueBindingCheck duplicate{key};
        duplicate.Observe(true, key, 0, false);
        duplicate.Observe(true, key, 0xffff, false);
        UniqueBindingCheck conflictFirst{key};
        conflictFirst.Observe(false, key, 0, false);
        conflictFirst.Observe(true, key, 0, false);
        UniqueBindingCheck conflictLast{key};
        conflictLast.Observe(true, key, 0, false);
        conflictLast.Observe(false, key, 1, true);
        UniqueBindingCheck wrongKey{key};
        wrongKey.Observe(true, otherKey, 0, false);
        UniqueBindingCheck modified{key};
        modified.Observe(true, key, 1, false);
        UniqueBindingCheck linked{key};
        linked.Observe(true, key, 0, true);
        if (duplicate.Matches() || conflictFirst.Matches() || conflictLast.Matches() || wrongKey.Matches() ||
            modified.Matches() || linked.Matches()) {
            return 6;
        }
    }
    return 0;
}
