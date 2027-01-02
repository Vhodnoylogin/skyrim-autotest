#pragma once
#include <string>
#include <cstring>

namespace observer::world::intro {
// SkyrimVR.esm overrides MQ101 but leaves MQQuickstart in Skyrim.esm.
// A mod supplying either record cannot opt into the stock quick start.
inline bool stockRecords(bool vr,const std::string& quest,const std::string& selector) {
    const auto stock=[](const std::string& file) {
        return _stricmp(file.c_str(),"Skyrim.esm")==0 || _stricmp(file.c_str(),"Update.esm")==0;
    };
    return stock(selector) && (stock(quest) || (vr && _stricmp(quest.c_str(),"SkyrimVR.esm")==0));
}
}
