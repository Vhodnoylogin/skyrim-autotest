#include "Display.h"

namespace queue {
Display format(const Json& status) {
    Display result;
    if(!status.is_object() || status.value("ok",false)!=true) {
        result.title=L"Queue unavailable. No launch state confirmed.";
        result.lines.push_back({L"Broker",L"Offline",L"Start the installed Queue broker",L"",L""});
        return result;
    }
    const auto& tickets=status.at("tickets");
    const auto& processes=status.at("processes");
    require(tickets.is_array() && processes.is_array(),"dashboardData");
    result.title=status.at("complete")==true?L"Launch Queue   /   0.8.0":L"Incomplete process view. Grants blocked.";
    result.title+=L"      "+std::to_wstring(tickets.size())+L" tickets     "+std::to_wstring(processes.size())+L" processes";
    for(const auto& row:tickets) {
        const auto& spec=row.at("spec");
        const auto age=row.at("ageMs").get<std::uint64_t>()/1000;
        auto reason=row.value("reason",row.value("blocker",""));
        if (row.contains("resource")) reason+=" / "+field(row,"resource");
        if (row.contains("blockingPid")) reason+=" #"+std::to_string(number(row,"blockingPid"));
        if (row.contains("offerFrom")) reason="Handoff offered";
        result.lines.push_back({L"#"+std::to_wstring(row.at("sequence").get<std::uint64_t>())+L"  "+
            launch::wide(field(spec,"requester")),launch::wide(field(row,"state")),
            launch::wide(field(spec,"target")+" / "+field(spec,"mode")+" / "+spec.value("access","interactive")),launch::wide(reason),
            std::to_wstring(age/60)+L"m "+std::to_wstring(age%60)+L"s"});
    }
    for(const auto& row:processes) {
        const auto id=row.value("identity",Json::object());
        const auto pid=id.value("pid",row.value("pid",0u));
        const auto label=row.value("processRole",row.value("target",""));
        result.lines.push_back({launch::wide(field(row,"kind"))+L"  #"+std::to_wstring(pid),
            row.value("idle",false)?L"Idle":L"Occupied",launch::wide(label),
            launch::wide(row.value("reason","")),launch::wide(row.value("profile",""))});
    }
    if(result.lines.empty()) result.lines.push_back({L"No pending tickets",L"",L"",L"",L""});
    return result;
}
} // namespace queue
