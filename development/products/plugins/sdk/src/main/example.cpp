#include "AutotestPlugin.h"

struct ActorPosition {
    static const char* Read(autotest::plugin::Json& out, const autotest::plugin::ActorView& view)
    {
        const auto& p=view.root.world.translate;
        out["position"]={p.x,p.y,p.z};
        return nullptr;
    }
};

AUTOTEST_PLUGIN(ActorPosition)
