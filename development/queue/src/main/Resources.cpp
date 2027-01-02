#include "Resources.h"
#include <algorithm>

namespace queue::resources {
namespace {
bool held(const Json& t) {
    const auto& state=t.at("state");
    return state=="acquired" || state=="returning" || state=="recovery";
}
const Json& claims(const Json& t) {
    static const Json missing=Json::object();
    return t.contains("resources")?t.at("resources"):missing;
}
std::string physical(const Json& a,const Json& b) {
    if (!a.contains("keys") || !b.contains("keys")) return {};
    for (const auto& [name,id]:a.at("keys").items()) {
        for (const auto& other:b.at("keys"))
            if (id==other) return name;
        if (b.contains("parents") && b.at("parents").contains(id.get<std::string>())) return name;
    }
    return {};
}
// A path alone cannot associate a foreign manager or game with a live grant.
bool belongsTo(const Json& row,const Json& owner,const Observation& snap) {
    if (!owner.contains("managerIdentity") || !row.contains("identity")) return false;
    const auto& manager=owner.at("managerIdentity");
    const auto& target=owner.at("spec").at("target");
    const auto sameManager=[&](const Json& r) {
        return r.at("kind")=="mo2" && r.contains("target") && r.at("target")==target &&
               r.contains("identity") && r.at("identity")==manager;
    };
    if (sameManager(row)) return true;
    if (row.at("kind")!="game" || !owner.contains("bound") ||
        row.at("identity")!=owner.at("bound").at("game")) return false;
    return std::any_of(snap.rows.begin(),snap.rows.end(),sameManager);
}
std::string processResource(const Json& spec,const Json& row) {
    const auto kind=field(row,"kind");
    if(access(spec)=="benchmark") return "performance";
    if(kind=="steamvr") {
        if(background(spec)) return "unverifiedSteamVR";
        return spec.at("edition")=="vr"?"steamVR":"foregroundInput";
    }
    if(kind=="mo2") return row.contains("target")?"manager":"unverifiedManager";
    if(kind=="vortex") return "unverifiedDeployment";
    if(kind=="loader" || kind=="game") return "gameRoot";
    return "unknownProcess";
}
}
std::string access(const Json& spec) { return spec.value("access","interactive"); }
bool background(const Json& spec) {
    return spec.at("edition")=="se" && spec.at("mode")=="flat" && access(spec)=="background";
}
void validate(const Json& spec) {
    if(spec.contains("access")) {
        fields(spec,{"requester","target","edition","mode","handoff","access"});
        field(spec,"access",32);
    } else fields(spec,{"requester","target","edition","mode","handoff"});
    field(spec,"requester",96);
    field(spec,"target",64);
    const auto edition=field(spec,"edition"),mode=field(spec,"mode");
    require((edition=="se" && mode=="flat") || (edition=="vr" && (mode=="virtual" || mode=="hardware")),"badTarget");
    require(spec.at("handoff").is_boolean(),"badHandoff");
    require(background(spec) || access(spec)=="interactive" || access(spec)=="benchmark","badAccess");
}
std::string overlap(const Json& first,const Json& otherTicket,bool requireIsolation) {
    const auto& a=first.at("spec");
    const auto& b=otherTicket.at("spec");
    if (access(a)=="benchmark" || access(b)=="benchmark") return "performance";
    if (a.at("target")==b.at("target")) return "manager";
    if (a.at("edition")==b.at("edition")) return a.at("edition")=="vr"?"steamVR":"gameSession";
    if (!background(a) && !background(b)) return "foregroundInput";
    const auto& one=claims(first);
    const auto& two=claims(otherTicket);
    if (auto resource=physical(one,two);!resource.empty()) return resource;
    if (auto resource=physical(two,one);!resource.empty()) return resource;
    if (requireIsolation && (!one.value("isolated",false) || !two.value("isolated",false))) return "unverifiedStorage";
    return {};
}

Json relevant(const Json& ticket,const Observation& snapshot,const Tickets& pending) {
    Json rows=Json::array();
    for (const auto& row:snapshot.rows) {
        if (row.at("kind")=="steamvr" && row.value("verifiedRuntime",false) && background(ticket.at("spec"))) continue;
        if (row.contains("resourceTarget")) {
            const auto target=field(row,"resourceTarget");
            if (snapshot.resources.contains(target)) {
                const auto other=std::find_if(pending.begin(),pending.end(),[&](const auto& item){
                    return held(item) && item.at("spec").at("target")==target && item.at("id")!=ticket.at("id");
                });
                if (other!=pending.end() && claims(*other)==snapshot.resources.at(target) &&
                    overlap(ticket,*other,true).empty() && belongsTo(row,*other,snapshot)) continue;
            }
        }
        rows.push_back(row);
    }
    return rows;
}

const Json* nextContender(const Json& donor,const Tickets& pending) {
    for (const auto& item:pending)
        if (item.at("state")=="queued" && !overlap(donor,item,false).empty()) return &item;
    return nullptr;
}

Json conflict(const Json& ticket,const Tickets& pending,const Observation& snapshot,Tick tick) {
    // A waiting foreground or benchmark ticket cannot use a busy manual
    // runtime. It preserves its place for the moment the runtime exits.
    const bool manualVr=background(ticket.at("spec")) && std::any_of(snapshot.rows.begin(),snapshot.rows.end(),
        [](const Json& row){return row.at("kind")=="steamvr" && row.value("verifiedRuntime",false);});
    for (const auto& other:pending) {
        if (other.at("id")==ticket.at("id")) continue;
        if (!held(other) && (other.at("sequence")>ticket.at("sequence") ||
            (manualVr && !background(other.at("spec"))))) continue;
        auto blocked=overlap(ticket,other,held(other));
        // Keep the short startup phase ordered. Before bind there is no
        // process proof with which the next manager can verify its peer.
        if (blocked.empty() && other.at("state")=="acquired" && !other.contains("bound"))
            blocked="managerStartup";
        if (!blocked.empty()) return {{"blocker","earlierTicket"},{"resource",blocked},{"blockingTicket",other.at("id")}};
    }
    if (!snapshot.fresh(tick)) return {{"blocker","unknownHost"},{"resource","processView"}};
    const auto rows=relevant(ticket,snapshot,pending);
    if (rows.empty()) return Json::object();
    const auto& first=rows.front();
    Json result={{"blocker","processesPresent"},{"resource",processResource(ticket.at("spec"),first)},
                 {"kind",first.at("kind")}};
    if(first.contains("identity")) result["blockingPid"]=first.at("identity").at("pid");
    else if(first.contains("pid")) result["blockingPid"]=first.at("pid");
    return result;
}
} // namespace queue::resources
