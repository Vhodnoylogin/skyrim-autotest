#include "Queue.h"
#include <windows.h>
#include <algorithm>
#include <charconv>
#include <set>
#include <vector>

namespace queue {
void require(bool ok,const char* reason) { if(!ok) throw Refusal(reason); }

Tick now() {
    FILETIME ft{};
    GetSystemTimePreciseAsFileTime(&ft);
    return (Tick(ft.dwHighDateTime)<<32) | ft.dwLowDateTime;
}

bool Observation::fresh(Tick tick) const {
    return complete && rows.is_array() && at>0 && tick>=at && tick-at<=5*second;
}

void fields(const Json& j,std::initializer_list<std::string_view> names) {
    require(j.is_object() && j.size()==names.size(),"wrongFields");
    for (auto name:names) require(j.contains(name),"wrongFields");
}
std::string field(const Json& j,std::string_view name,std::size_t limit) {
    require(j.contains(name) && j.at(name).is_string(),"stringRequired");
    auto s=j.at(name).get<std::string>();
    require(!s.empty() && s.size()<=limit && std::none_of(s.begin(),s.end(),[](unsigned char c){
        return c<32 || c==127;
    }),"invalidText");
    return s;
}
std::string key(const Json& row,std::string_view name,std::size_t length) {
    auto s=field(row,name,length);
    require(s.size()==length && s.find_first_not_of("0123456789abcdef")==s.npos,"invalidKey");
    return s;
}
std::uint64_t decimal(const Json& row,std::string_view name) {
    auto s=field(row,name,20);
    std::uint64_t value=0;
    auto r=std::from_chars(s.data(),s.data()+s.size(),value);
    require(r.ec==std::errc{} && r.ptr==s.data()+s.size() && value && std::to_string(value)==s,"invalidTimestamp");
    return value;
}
std::uint32_t number(const Json& row,std::string_view name) {
    const auto& v=row.at(name);
    require(v.is_number_integer() && v>0 && v<=UINT32_MAX,"invalidNumber");
    return v.get<std::uint32_t>();
}
Json parse(std::string_view text) {
    require(!text.empty() && text.size()<=4*1024*1024 && text.find('\0')==text.npos,"badSize");
    using Event=Json::parse_event_t;
    std::vector<std::set<std::string>> objects;
    return Json::parse(text,[&](int depth,Event event,Json& value) {
        require(depth<=30,"tooDeep");
        if (event==Event::object_start) objects.emplace_back();
        if (event==Event::key) require(objects.back().insert(value.get<std::string>()).second,"duplicateKey");
        if (event==Event::object_end) objects.pop_back();
        return true;
    });
}
Json identity(const launch::Peer& peer) {
    return {{"pid",peer.pid},{"creationTimeText",peer.birth},{"path",launch::utf8(peer.image.native())}};
}
} // namespace queue
