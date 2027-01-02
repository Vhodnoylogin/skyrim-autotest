#include "SkyrimGame.h"
#include "DevBenchHost.h"
#include "QueueAuthority.h"
#include <autotest/Execution.h>
#include <cstring>

namespace observer::world {
namespace {
void HandleActions(void* context,const char* text,void* sink,DevBenchAPI::WriteFn write) {
    try {
        const auto length=text ? strnlen_s(text,autotest::maxInput+1) : 0;
        const auto result=static_cast<autotest::Execution*>(context)->exchange({text?text:"",length});
        write(sink,result.c_str());
    } catch (...) {write(sink,R"({"ok":false,"error":"actionTransportError"})");}
}
}

void RegisterActions() {
    auto* host=SkyrimAutotest::CompatibleHost();
    if (!host) return;
    static SkyrimGame game;
    static autotest::adapters::QueueAuthority authority;
    static autotest::Execution execution(game,authority);
    const autotest::Json descriptor{{"description","Autotest 0.10.0 typed scenarios, individual actions and receipts"},
                                    {"readOnly",false},{"inputSchema",autotest::schema()}};
    const bool fresh=host->RegisterTool("autotest",descriptor.dump().c_str(),HandleActions,&execution);
    if (!fresh) spdlog::warn("Autotest registration collided with an existing tool");
    else spdlog::info("Registered Autotest actions with DevBench {}",host->GetBuildNumber());
}
}  // namespace observer::world
