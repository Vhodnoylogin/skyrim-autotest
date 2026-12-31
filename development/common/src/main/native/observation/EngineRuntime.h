#pragma once

#include <SKSE/SKSE.h>

namespace autotest::observation {

inline bool ExactSEThreadRuntime(REL::Version loader, bool editor, bool vr, REL::Version executable) noexcept
{
    return !editor && !vr && loader == SKSE::RUNTIME_SSE_1_7_104 && executable == SKSE::RUNTIME_SSE_1_7_104;
}

// A valid flat loader without a qualified direct pump can load an inert
// observer. Never claim a valid anchor or register an unsupported action.
inline bool UnanchoredFlat(const SKSE::LoadInterface* load)
{
    if (!load || load->IsEditor()) return false;
    const auto v = load->RuntimeVersion();
    return v.major() == 1 && v.minor() >= 5 && v != SKSE::RUNTIME_SSE_1_7_104;
}

struct EngineAnchors {
    bool se = false;
    bool vr = false;
};

inline EngineAnchors AnchoredRuntime(const SKSE::LoadInterface* load)
{
    if (!load || load->IsEditor()) {
        return {};
    }
    const auto loader = load->RuntimeVersion();
    if (loader == SKSE::RUNTIME_SSE_1_7_104) {
        return {ExactSEThreadRuntime(loader, false, REL::Module::IsVR(), REL::Module::get().version()), false};
    }
    constexpr std::uint32_t packedSKSEVR2012 = (2u << 24) | (12u << 4);
    if (loader == REL::Version{1, 4, 15, 1} && load->SKSEVersion() == packedSKSEVR2012) {
        return {false, REL::Module::IsVR() && REL::Module::get().version() == SKSE::RUNTIME_VR_1_4_15};
    }
    return {};
}

}
