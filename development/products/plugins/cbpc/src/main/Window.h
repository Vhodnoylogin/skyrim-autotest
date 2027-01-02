#pragma once
// Adapted from CLAW's vr_cbpc_events/Window.h. See plugins/NOTICE.md.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <string_view>

namespace cbpc {
inline constexpr std::array<std::string_view,5> names{
    "CBPCPlayerCollisionEvent","CBPCPlayerCollisionWithFemaleEvent","CBPCPlayerCollisionWithMaleEvent",
    "CBPCPlayerGenitalCollisionWithFemaleEvent","CBPCPlayerGenitalCollisionWithMaleEvent"};
inline constexpr std::size_t capacity=128;
inline constexpr std::uint64_t idleLimitNs=60'000'000'000ULL;
struct Identity {
    std::uint32_t form, handle, cell;
    std::uint64_t epoch;
    std::uintptr_t sender, root;
    bool operator==(const Identity&) const = default;
};
struct Event {
    std::uint64_t sequence, ns;
    std::uint32_t frame;
    float number;
    std::uint8_t kind, length;
    std::array<char,128> label;
};
struct Window {
    Identity actor{};
    std::uint64_t start{}, last{}, sequence{}, dropped{}, unattributed{};
    std::array<Event,capacity> events{};

    bool bind(Identity key, std::uint64_t ns)
    {
        const bool changed=actor!=key || ns<last || ns-last>idleLimitNs;
        if (changed) {
            actor=key;
            start=ns;
            sequence=dropped=unattributed=0;
        }
        last=ns;
        return changed;
    }
    void record(std::uintptr_t sender, std::uint8_t kind, std::string_view label, float number,
                std::uint64_t ns, std::uint32_t frame)
    {
        if (!actor.sender || ns<start || kind>=names.size() || (ns>last && ns-last>idleLimitNs)) return;
        if (!sender) { ++unattributed; return; }
        if (sender!=actor.sender) return;
        if (label.size()>events[0].label.size() || !std::isfinite(number) ||
            std::ranges::any_of(label,[](unsigned char c){return c<32 || c>126;})) {
            ++dropped;
            return;
        }
        if (sequence>=capacity) ++dropped;
        auto& row=events[sequence%capacity];
        row={++sequence,ns,frame,number,kind,static_cast<std::uint8_t>(label.size())};
        std::ranges::copy(label,row.label.begin());
    }
};
}
