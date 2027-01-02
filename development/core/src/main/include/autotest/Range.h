#pragma once
#include <algorithm>
#include <cmath>
#include <limits>

namespace autotest {
// UI controls can expose values rounded to a single-precision step. Accept
// this small representation error but do not silently clamp an input.
struct Range {
    double minimum,maximum,step;
    bool valid() const {
        return std::isfinite(minimum) && std::isfinite(maximum) && std::isfinite(step) &&
            minimum<=maximum && step>0 && std::isfinite((maximum-minimum)/step);
    }
    bool accepts(double value) const {
        if (!valid() || !std::isfinite(value) || value<minimum || value>maximum) return false;
        auto ticks=(value-minimum)/step;
        auto tolerance=std::min(0.0005,4*std::numeric_limits<float>::epsilon()*std::max(1.,std::abs(ticks)));
        return std::abs(std::round(ticks)-ticks)<=tolerance;
    }
};
}
