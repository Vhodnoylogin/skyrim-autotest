#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <optional>

namespace autotest::look {
using Vector = std::array<float, 3>;

struct Basis {
    Vector forward, right, up;
};

// The callback projects into fractions of the live viewport. Horizontal grows
// toward the right of that viewport, vertical grows toward its top.
struct Projected {
    float horizontal, vertical, depth;
};

inline bool Finite(const Vector& v)
{
    return std::all_of(v.begin(), v.end(), [](float component) { return std::isfinite(component); });
}

inline float Dot(const Vector& a, const Vector& b)
{
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

inline Vector Cross(const Vector& a, const Vector& b)
{
    return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
}

inline Vector Offset(const Vector& origin, const Vector& direction, float step)
{
    return {origin[0] + direction[0] * step, origin[1] + direction[1] * step, origin[2] + direction[2] * step};
}

inline bool Valid(const std::optional<Projected>& sample)
{
    return sample && std::isfinite(sample->horizontal) && std::isfinite(sample->vertical) &&
           std::isfinite(sample->depth) && sample->depth > 0;
}

template <class Project>
std::optional<Basis> IdentifyBasis(const Vector& origin, const Vector& centreRay,
                                   const std::array<Vector, 3>& axes, float distance, Project&& project)
{
    if (!Finite(origin) || !Finite(centreRay) || std::abs(Dot(centreRay, centreRay) - 1.f) > .005f ||
        !std::isfinite(distance) || distance < 1.f) {
        return std::nullopt;
    }
    for (std::size_t i = 0; i < axes.size(); ++i) {
        if (!Finite(axes[i]) || std::abs(Dot(axes[i], axes[i]) - 1.f) > .005f) {
            return std::nullopt;
        }
        for (std::size_t j = 0; j < i; ++j) {
            if (std::abs(Dot(axes[i], axes[j])) > .005f) {
                return std::nullopt;
            }
        }
    }
    if (Dot(Cross(axes[0], axes[1]), axes[2]) < .99f) {
        return std::nullopt;
    }

    std::optional<std::size_t> depthAxis;
    Vector forward{}, forwardProbe{};
    for (std::size_t i = 0; i < axes.size(); ++i) {
        for (const float sign : {-1.f, 1.f}) {
            const auto direction = Offset({}, axes[i], sign);
            // The engine projection divides by the absolute homogeneous depth.
            // The independent ray selects the correct forward hemisphere.
            if (Dot(direction, centreRay) < .99f) {
                continue;
            }
            const auto point = Offset(origin, direction, distance);
            const auto sample = project(point);
            if (Valid(sample) && std::abs(sample->horizontal - .5f) < .06f && std::abs(sample->vertical - .5f) < .06f) {
                if (depthAxis) {
                    return std::nullopt;
                }
                depthAxis = i;
                forward = direction;
                forwardProbe = point;
            }
        }
    }
    if (!depthAxis) {
        return std::nullopt;
    }

    std::optional<Vector> right, up;
    for (std::size_t i = 0; i < axes.size(); ++i) {
        if (i == *depthAxis) {
            continue;
        }
        const auto plus = project(Offset(forwardProbe, axes[i], distance / 8.f));
        const auto minus = project(Offset(forwardProbe, axes[i], -distance / 8.f));
        if (!Valid(plus) || !Valid(minus)) {
            return std::nullopt;
        }
        const auto dx = plus->horizontal - minus->horizontal;
        const auto dy = plus->vertical - minus->vertical;
        if (std::abs(dx) > .02f && std::abs(dy) < .05f * std::abs(dx) && !right) {
            right = Offset({}, axes[i], std::copysign(1.f, dx));
        } else if (std::abs(dy) > .02f && std::abs(dx) < .05f * std::abs(dy) && !up) {
            up = Offset({}, axes[i], std::copysign(1.f, dy));
        } else {
            return std::nullopt;
        }
    }
    if (!right || !up || Dot(Cross(*right, forward), *up) < .99f) {
        return std::nullopt;
    }
    return Basis{forward, *right, *up};
}
}
