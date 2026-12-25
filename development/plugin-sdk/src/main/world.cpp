#include "AutotestPlugin.h"

struct WorldSample {
    static const char* Read(autotest::plugin::Json& out)
    {
        const auto* player=RE::PlayerCharacter::GetSingleton();
        const auto* cell=player ? player->GetParentCell() : nullptr;
        if (!cell || !cell->IsAttached()) return "cell_unavailable";
        out["playerCell"]=cell->GetFormID();
        return nullptr;
    }
};

AUTOTEST_PLUGIN(WorldSample)
