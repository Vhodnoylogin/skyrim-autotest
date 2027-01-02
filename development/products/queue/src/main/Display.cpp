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
    require(tickets.is_array(),"dashboardData");
    result.title=L"Launch Queue   /   0.8.0      "+std::to_wstring(tickets.size())+L" tickets";
    for(const auto& row:tickets) {
        const auto& spec=row.at("spec");
        const auto age=row.at("ageMs").get<std::uint64_t>()/1000;
        auto reason=row.value("reason",row.value("blocker",""));
        if (row.contains("resource")) reason+=" / "+field(row,"resource");
        if (reason.empty() && row.contains("phase")) reason="Bridge / "+field(row,"phase");
        if (row.contains("offerFrom")) reason="Handoff offered";
        if(reason.empty() && row.at("state")=="acquired") reason="Manager opening only";
        result.lines.push_back({L"#"+std::to_wstring(row.at("sequence").get<std::uint64_t>())+L"  "+
            launch::wide(field(spec,"requester")),launch::wide(field(row,"state")),
            launch::wide(field(spec,"target")+" / "+field(spec,"mode")+" / "+spec.value("access","interactive")),launch::wide(reason),
            std::to_wstring(age/60)+L"m "+std::to_wstring(age%60)+L"s"});
    }
    if(result.lines.empty()) result.lines.push_back({L"No pending tickets",L"",L"",L"",L""});
    return result;
}
} // namespace queue
