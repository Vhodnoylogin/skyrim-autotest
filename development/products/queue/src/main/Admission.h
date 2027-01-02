#pragma once
#include "Queue.h"

namespace queue {
inline constexpr char admissionSchema[]="bridge-admission/1";
inline Json envelope(bool ok=true) {
    return {{"protocol",launch::protocol},{"version",launch::version},{"ok",ok}};
}
inline Json reject(const char* code) {
    auto r=envelope(false); r["error"]=code; return r;
}
inline bool expired(Tick last,Tick at) { return at<last || at-last>lifetime; }
inline bool settled(const Json& t) {
    if(!t.contains("admission")) return true;
    const auto& phase=t.at("admission").at("phase");
    return phase=="restored" || phase=="persistent";
}
inline void forgetGame(Json& t) {
    for(auto name:{"binding","bound","nonce","session","gameProof"}) t.erase(name);
}
inline void interrupt(Json& t,const char* reason) {
    t["state"]="recovery";
    t["reason"]=reason;
    for(auto name:{"offered","next","transfer"}) t.erase(name);
    if(!settled(t)) t["admission"]["phase"]="recovery";
    forgetGame(t);
}
bool sameManager(const Json& t,const launch::Peer& peer);
void delegate(Json& t,const Json& details,Tick tick,const PeerLookup& identify,bool recovery);
void bindGame(Json& t,const Json& binding);
} // namespace queue
