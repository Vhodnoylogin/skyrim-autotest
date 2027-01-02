#include "autotest/Inventory.h"
#include <nlohmann/json.hpp>
#include <cwchar>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string_view>

namespace {
using namespace autotest::cosave;
using Json=nlohmann::json;
constexpr char schema[]="autotest-cosave/1";
std::string hex(Id value) {
    std::ostringstream text;
    text<<"0x"<<std::uppercase<<std::hex<<std::setw(8)<<std::setfill('0')<<value;
    return text.str();
}
Json counts(const Counts& c) {
    return {{"pluginBlocks",c.blocks},{"records",c.records},{"payloadBytes",c.payload},
            {"pluginHeaderBytes",12*c.blocks},{"recordHeaderBytes",12*c.records},{"totalBytes",c.bytes()}};
}
Json inventory(const Inventory& file) {
    auto result=counts(file.totals);
    result.update({{"fileHeaderBytes",20},{"totalBytes",20+file.totals.bytes()},{"fileBytes",file.size},
                   {"sha256",file.sha256},{"formatVersion",file.format},{"skseVersion",file.skse},
                   {"runtimeVersion",file.runtime},{"plugins",Json::array()}});
    for (const auto& [id,plugin] : file.plugins) {
        auto row=counts(plugin.totals);
        row.update({{"serializationId",id},{"serializationIdHex",hex(id)},{"groups",Json::array()}});
        for (const auto& [key,c] : plugin.groups) {
            auto entry=counts(c);
            entry.erase("pluginBlocks");
            entry.erase("pluginHeaderBytes");
            entry.update({{"type",key.type},{"typeHex",hex(key.type)},{"version",key.version}});
            row["groups"].push_back(std::move(entry));
        }
        result["plugins"].push_back(std::move(row));
    }
    return result;
}
std::int64_t diff(Size before,Size after) {
    return static_cast<std::int64_t>(after)-static_cast<std::int64_t>(before);
}
Json delta(Counts a,Counts b) {
    const auto growth=diff(a.bytes(),b.bytes());
    const auto status=a.bytes()==0?"added":b.bytes()==0?"removed":growth>0?"grew":growth<0?"shrank":"changed";
    return {{"status",status},{"pluginBlocks",diff(a.blocks,b.blocks)},{"records",diff(a.records,b.records)},
            {"payloadBytes",diff(a.payload,b.payload)},{"headerBytes",diff(a.headers(),b.headers())},
            {"totalBytes",growth}};
}
Json changes(const Inventory& a,const Inventory& b) {
    auto result=delta(a.totals,b.totals);
    result.erase("status");
    result["plugins"]=Json::array();
    for (const auto& change : compare(a,b)) {
        auto row=delta(change.before,change.after);
        row.update({{"serializationId",change.id},{"serializationIdHex",hex(change.id)},{"groups",Json::array()}});
        for (const auto& group : change.groups) {
            auto g=delta(group.before,group.after);
            g.erase("pluginBlocks");
            g.update({{"type",group.key.type},{"typeHex",hex(group.key.type)},{"version",group.key.version}});
            row["groups"].push_back(std::move(g));
        }
        result["plugins"].push_back(std::move(row));
    }
    result["sameBytes"]=a.sha256==b.sha256;
    result["sameStructure"]=result["plugins"].empty();
    return result;
}
void print(const Json& obj) { std::cout<<obj.dump()<<'\n'; }
int error(const char* reason,const char* input,Json offset) {
    print({{"schema",schema},{"ok",false},{"error",reason},{"input",input},{"offset",offset}});
    return 2;
}
}
int wmain(int argc,wchar_t** argv) {
    const std::wstring_view op=argc>1?argv[1]:L"";
    if (argc==1 || (argc==2 && op==L"--help")) {
        std::cout<<"Autotest Save Inspector " INSPECTOR_VERSION "\n"
            "AutotestSaveInspector inspect COPY.skse\n"
            "AutotestSaveInspector compare BEFORE.skse AFTER.skse\n"
            "Read-only JSON. Deltas are AFTER minus BEFORE. See START-HERE.md.\n";
        return 0;
    }
    if (argc==2 && op==L"--version") {
        std::cout<<INSPECTOR_VERSION<<'\n';
        return 0;
    }
    const bool pair=op==L"compare";
    if (!(pair?argc==4:op==L"inspect" && argc==3)) return error("usage","command",nullptr);
    const char* input=pair?"before":"file";
    try {
        auto read=[](const std::filesystem::path& p){
            if (_wcsicmp(p.extension().c_str(),L".skse")!=0) throw Error("expectedSkseCopy",0);
            return inspect(p);
        };
        auto first=read(argv[2]);
        Json report={{"schema",schema},{"version",INSPECTOR_VERSION},{"ok",true}};
        if (pair) {
            input="after";
            auto second=read(argv[3]);
            report.update({{"operation","compare"},{"before",inventory(first)},{"after",inventory(second)},
                           {"delta",changes(first,second)}});
        } else report.update({{"operation","inspect"},{"file",inventory(first)}});
        print(report);
        return std::cout?0:3;
    } catch(const Error& e) { return error(e.what(),input,e.offset); }
    catch(const std::exception&) { return error("analysisFailed",input,nullptr); }
}
