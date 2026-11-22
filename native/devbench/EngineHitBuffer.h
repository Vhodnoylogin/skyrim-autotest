#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>

namespace dvb::EngineHitWitness {
// Only scalar callback data; this helper neither knows nor retains engine objects.
struct HitRecord {
    std::uint64_t sequence{}, qpcTicks{};
    std::uint32_t causeForm{}, targetForm{}, sourceForm{}, projectileForm{};
    std::uint8_t flags{};
};
constexpr std::uint64_t AddLoss(std::uint64_t left, std::uint64_t right) noexcept {
    constexpr auto maximum = std::numeric_limits<std::uint64_t>::max();
    return right > maximum - left ? maximum : left + right;
}
struct HitBuffer {
    static constexpr std::size_t capacity = 32;
    std::array<HitRecord, capacity> records{};
    std::size_t count{};
    std::uint64_t sequence{}, loss{};

    void Push(HitRecord record) noexcept {
        if (sequence == std::numeric_limits<std::uint64_t>::max()) {
            loss = AddLoss(loss, 1);
            return;
        }
        record.sequence = ++sequence;
        if (count == capacity) {
            loss = AddLoss(loss, 1);
            return;  // Preserve the first bounded records; never silently evict.
        }
        records[count++] = record;
    }
};
}
