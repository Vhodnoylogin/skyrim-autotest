#include "Resources.h"
#include <windows.h>
#include <fstream>

namespace queue {
namespace fs=std::filesystem;
std::string contents(const fs::path& path) {
    std::ifstream stream(path,std::ios::binary|std::ios::ate);
    const auto size=stream.tellg();
    require(size>0 && size<=1024*1024,"configUnavailable");
    std::string data(static_cast<std::size_t>(size),'\0');
    stream.seekg(0);
    require(stream.read(data.data(),size).good() && stream.peek()==EOF,"configChanged");
    return data;
}
bool samePath(const fs::path& left,const fs::path& right) {
    if(!left.is_absolute() || !right.is_absolute()) return false;
    return CompareStringOrdinal(left.lexically_normal().c_str(),-1,right.lexically_normal().c_str(),-1,TRUE)==CSTR_EQUAL;
}

Targets targets(const Json& config) {
    fields(config,{"schema","targets"});
    const auto& rows=config.at("targets");
    require(config.at("schema")=="launch-targets/2" && rows.is_array() && !rows.empty() && rows.size()<=32,
            "invalidConfiguration");
    Targets result;
    for(const auto& row:rows) {
        fields(row,{"id","edition","provider","manager","resource"});
        Target t{field(row,"id",64),field(row,"edition"),field(row,"provider"),
                 field(row,"resource",64),launch::wide(field(row,"manager",2048))};
        require(t.edition=="se" || t.edition=="vr","wrongEdition");
        require(t.provider=="mo2" || t.provider=="vortex","unknownProvider");
        // Only compare the configured IPC peer name. Never resolve a game path.
        t.manager.make_preferred();
        const auto& path=t.manager.native();
        require(t.manager.is_absolute() && t.manager.root_name().native().size()==2 && t.manager.has_filename() &&
                t.manager.lexically_normal().native()==path && path.find(L':',2)==path.npos,"absoluteLocalPathRequired");
        require(t.resource.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789._-")==t.resource.npos,
                "invalidResource");
        for(const auto& prior:result) require(prior.id!=t.id,"ambiguousTarget");
        result.push_back(std::move(t));
    }
    return result;
}

namespace resources {
std::string access(const Json& spec) { return spec.value("access","interactive"); }
Json declaration(const Json& spec,const Targets& registry) {
    if(spec.contains("access")) {
        fields(spec,{"requester","target","edition","mode","handoff","access"});
        field(spec,"access",32);
    } else fields(spec,{"requester","target","edition","mode","handoff"});
    field(spec,"requester",96);
    const auto id=field(spec,"target",64),edition=field(spec,"edition"),mode=field(spec,"mode");
    require((edition=="se" && mode=="flat") || (edition=="vr" && (mode=="virtual" || mode=="hardware")),"badTarget");
    require(spec.at("handoff").is_boolean(),"badHandoff");
    require((edition=="se" && access(spec)=="background") || access(spec)=="interactive" ||
            access(spec)=="benchmark","badAccess");
    for(const auto& target:registry) if(target.id==id && target.edition==edition)
        return {{"manager",launch::utf8(target.manager.native())},{"provider",target.provider},{"resource",target.resource}};
    throw Refusal("unknownTarget");
}

namespace {
std::string overlap(const Json& first,const Json& other) {
    const auto& a=first.at("spec");
    const auto& b=other.at("spec");
    if (access(a)=="benchmark" || access(b)=="benchmark") return "performance";
    const auto& one=first.at("registration");
    const auto& two=other.at("registration");
    if (one.at("resource")==two.at("resource")) return "declaredResource";
    if (a.at("target")==b.at("target") ||
        samePath(launch::wide(field(one,"manager",2048)),launch::wide(field(two,"manager",2048)))) return "manager";
    if (a.at("edition")==b.at("edition")) return "gameSession";
    if (access(a)!="background" && access(b)!="background") return "foregroundInput";
    return {};
}
}
const Json* nextContender(const Json& donor,const Tickets& pending) {
    for (const auto& item:pending)
        if (item.at("state")=="queued" && !overlap(donor,item).empty()) return &item;
    return nullptr;
}
Json conflict(const Json& ticket,const Tickets& pending) {
    // FIFO only among contenders for a declared slot. A Bridge may subsequently
    // identify a shared resource even when the administrative labels differ.
    for(const auto& other:pending) {
        if(other.at("id")==ticket.at("id")) continue;
        if(other.at("state")=="queued" && other.at("sequence")>ticket.at("sequence")) continue;
        const auto reason=overlap(ticket,other);
        if(!reason.empty()) return {{"blocker","earlierTicket"},{"resource",reason},{"blockingTicket",other.at("id")}};
    }
    return Json::object();
}
}
} // namespace queue
