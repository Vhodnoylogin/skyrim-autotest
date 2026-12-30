#pragma once

// DevBench 1.44 declares a game-neutral interface. Own the Skyrim includes here.
#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>
#include "DevBenchAPI.h"

namespace SkyrimAutotest {
// DevBench exposes major * 10000 + minor * 100 + patch through Interface001.
// A header can describe an older, compatible ABI prefix than the runtime we require.
inline constexpr unsigned MinimumDevBenchBuild = 14400;

inline DevBenchAPI::IDevBenchInterface001* CompatibleHost()
{
    auto* host = DevBenchAPI::GetDevBenchInterface001();
    return host && host->GetBuildNumber() >= MinimumDevBenchBuild ? host : nullptr;
}
}
