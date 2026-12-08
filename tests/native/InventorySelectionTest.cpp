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
    return 0;
}
