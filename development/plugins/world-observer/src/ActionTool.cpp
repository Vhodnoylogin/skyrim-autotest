#include "SkyrimGame.h"
#include "DevBenchHost.h"
#include "DevBenchEndpoint.h"
#include "QueueAuthority.h"

namespace observer::world {
void RegisterActions() {
    auto* host=SkyrimAutotest::CompatibleHost();
    if (!host) return;
    static SkyrimGame game;
    static autotest::adapters::QueueAuthority authority;
    static autotest::Execution execution(game,authority);
    const bool fresh=autotest::adapters::DevBenchEndpoint::attach(*host,execution);
    if (!fresh) spdlog::warn("Autotest registration collided with an existing tool");
    else spdlog::info("Registered Autotest actions with DevBench {}",host->GetBuildNumber());
}
}  // namespace observer::world
