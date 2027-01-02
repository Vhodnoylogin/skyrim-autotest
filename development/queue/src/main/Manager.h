#pragma once
#include "Queue.h"
#include <vector>
#include <map>

namespace queue {
struct Target {
    std::string id,edition,provider;
    std::filesystem::path manager,game,steamVr;
    unsigned port=0,wanted=0;
    std::map<std::string,std::filesystem::path> storage;
};
Json physicalResources(const Target& target);
bool samePath(const std::filesystem::path& left,const std::filesystem::path& right);
Json managerStatus(const Target& target,const launch::Peer& peer,const Json& observation);
Json checkLaunch(const Target& target,const Json& binding,const Json& manager,const Json& record,
                 const launch::Peer& game);

// Uses the observer token with loopback GETs only. The operator uses a
// separate Bridge client to select, prepare, run, checkpoint and restore.
class Bridge {
public:
    Bridge(Target target,launch::Peer manager);
    Json status() const;
    Json proof(const Json& binding) const;
private:
    Target target_;
    launch::Peer manager_;
    Json read(const std::wstring& route) const;
};
} // namespace queue
