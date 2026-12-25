#pragma once
#include <cstdint>

// Enabled only in an explicitly staged FSMP diagnostic build. No game pointers
// escape the simulation callback, only opaque identity tokens for equality tests.
namespace fsmp_probe {
inline constexpr std::uint32_t abi=1, capacity=256;
using Key=std::uintptr_t;
struct Owner {
    Key node, skeleton;
    float gravityFactor, windFactor;
};
struct Contact {
    Key a,b;
    std::uint32_t substep;
    float pointA[3],pointB[3],normalB[3];
    float distance, appliedImpulse;
};
struct Frame {
    std::uint32_t substeps,count,dropped;
    Contact points[capacity];
};
struct Interface {
    std::uint32_t version, frameSize;
    bool (*owner)(Key body,Owner& out) noexcept;
    const Frame* (*solved)() noexcept;
};
using Query=const Interface* (*)() noexcept;
}
