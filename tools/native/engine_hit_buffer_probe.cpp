// Compile/run offline; no SDK or game required. Checks remain active under NDEBUG.
#include "../../native/devbench/EngineHitBuffer.h"
#include <cstdint>
#include <limits>

int main() {
    using namespace dvb::EngineHitWitness;
    HitBuffer buffer;
    for (std::uint32_t i = 0; i < HitBuffer::capacity; ++i)
        buffer.Push({0, 1000 + i, 0x14, 0xff000123, 0x1234, 0, std::uint8_t(i % 16)});
    if (buffer.count != 32 || buffer.sequence != 32 || buffer.loss != 0) return 1;
    for (std::size_t i = 0; i < buffer.count; ++i)
        if (buffer.records[i].sequence != i + 1 || buffer.records[i].qpcTicks != 1000 + i ||
            buffer.records[i].causeForm != 0x14 || buffer.records[i].targetForm != 0xff000123 ||
            buffer.records[i].sourceForm != 0x1234 || buffer.records[i].projectileForm != 0) return 2;
    buffer.Push({0, 2000, 0x14, 0xff000123, 0x5678, 0, 8});
    if (buffer.count != 32 || buffer.sequence != 33 || buffer.loss != 1 ||
        buffer.records[0].qpcTicks != 1000 || buffer.records[31].qpcTicks != 1031) return 3;
    buffer = {};
    buffer.Push({0, 3000, 0x14, 0xff000456, 0, 0, 0});
    if (buffer.count != 1 || buffer.sequence != 1 || buffer.loss != 0) return 4;
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    if (AddLoss(maximum, 1) != maximum || AddLoss(maximum - 1, 2) != maximum || AddLoss(3, 4) != 7) return 5;
    buffer.sequence = maximum;
    buffer.Push({});
    if (buffer.count != 1 || buffer.sequence != maximum || buffer.loss != 1) return 6;
    return 0;
}
