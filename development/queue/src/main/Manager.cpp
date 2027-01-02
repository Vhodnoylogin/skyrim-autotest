#include "Manager.h"
#include <winsock2.h>
#include <windows.h>
#include <iphlpapi.h>
#include <winhttp.h>
#include <charconv>
#include <fstream>

namespace queue {
namespace {
using Path=std::filesystem::path;
std::string expectedEdition(const Target& target) {
    return target.edition=="se"?"SkyrimSE":"SkyrimVR";
}

void verifyPort(unsigned port,std::uint32_t pid) {
    DWORD bytes=0;
    auto rc=GetExtendedTcpTable(nullptr,&bytes,FALSE,AF_INET,TCP_TABLE_OWNER_PID_LISTENER,0);
    require(rc==ERROR_INSUFFICIENT_BUFFER && bytes && bytes<=16*1024*1024,"listenerUnavailable");
    std::vector<unsigned char> table(bytes);
    require(GetExtendedTcpTable(table.data(),&bytes,FALSE,AF_INET,TCP_TABLE_OWNER_PID_LISTENER,0)==NO_ERROR,
            "listenerChanged");
    auto rows=reinterpret_cast<const MIB_TCPTABLE_OWNER_PID*>(table.data());
    unsigned matches=0;
    for(DWORD i=0;i<rows->dwNumEntries;++i) {
        const auto& row=rows->table[i];
        if (ntohs(static_cast<u_short>(row.dwLocalPort))!=port ||
            (row.dwLocalAddr!=htonl(INADDR_LOOPBACK) && row.dwLocalAddr!=0)) continue;
        require(row.dwLocalAddr==htonl(INADDR_LOOPBACK) && row.dwOwningPid==pid,"differentListener");
        ++matches;
    }
    require(matches==1,"missingListener");
}

std::wstring observer(const Target& target) {
    auto dir=target.manager.parent_path();
    auto name=L"observer-mo2aibridge-token"+(target.wanted==target.port?std::wstring{}:L"-"+std::to_wstring(target.port))+L".txt";
    for (const auto& component:{Path("runtime"),Path("MO2ApIBridge"),Path(name)}) {
        dir/=component;
        const auto attrs=GetFileAttributesW(dir.c_str());
        require(attrs!=INVALID_FILE_ATTRIBUTES && !(attrs&FILE_ATTRIBUTE_REPARSE_POINT),"observerUnavailable");
    }
    std::ifstream stream(dir,std::ios::binary);
    char buffer[257]{};
    stream.read(buffer,sizeof(buffer));
    require(stream.eof() && stream.gcount()>0 && stream.gcount()<257,"observerUnavailable");
    std::string token(buffer,static_cast<std::size_t>(stream.gcount()));
    while(!token.empty() && (token.back()=='\r' || token.back()=='\n')) token.pop_back();
    require(token.starts_with("observer-") && token.size()>=41 &&
            token.find_first_not_of("0123456789abcdefABCDEF",9)==token.npos,"observerUnavailable");
    return L"X-Token: "+launch::wide(token);
}
struct Http {
    HINTERNET value;
    explicit Http(HINTERNET h):value(h){require(h!=nullptr,"bridgeUnavailable");}
    Http(const Http&)=delete;
    ~Http(){WinHttpCloseHandle(value);}
};
std::wstring encode(std::string_view text) {
    std::wstring out;
    for(unsigned char c:text) {
        if((c>='a'&&c<='z') || (c>='A'&&c<='Z') || (c>='0'&&c<='9') || c=='_' || c=='-' || c=='.' || c=='~')
            out+=wchar_t(c);
        else {
            constexpr wchar_t hex[]=L"0123456789ABCDEF";
            out+=L'%';out+=hex[c>>4];out+=hex[c&15];
        }
    }
    return out;
}
void same(const Json& one,const Json& two,std::initializer_list<std::string_view> keys) {
    for(auto k:keys) require(field(one,k)==field(two,k),"bindingChanged");
}
} // namespace

bool samePath(const Path& left,const Path& right) {
    if(!left.is_absolute() || !right.is_absolute()) return false;
    return CompareStringOrdinal(left.lexically_normal().c_str(),-1,right.lexically_normal().c_str(),-1,TRUE)==CSTR_EQUAL;
}
Json managerStatus(const Target& target,const launch::Peer& peer,const Json& session) {
    require(samePath(peer.image,target.manager) && number(session,"mo2Pid")==peer.pid &&
            field(session,"mo2CreationTimeText")==peer.birth,"managerChanged");
    decimal(session,"mo2CreationTimeText");
    const auto& features=session.at("capabilities");
    require(features.at("observerAccess")==true && features.at("operationLookup")=="route-operation/1" &&
            features.at("launchBinding")=="lease-process/1" && features.at("launchStatus")=="bound-launch/1" &&
            features.at("environmentReservation")=="manager-reservation/1","bridgeCapabilities");
    const auto& ping=session.at("ping");
    require(ping.at("ok")==true && ping.at("game")==expectedEdition(target),"wrongGame");
    if (!target.storage.empty()) {
        auto check=[&](const char* slot,const Json& data,const char* name) {
            require(samePath(target.storage.at(slot),launch::wide(field(data,name,2048))),"managerStorageChanged");
        };
        check("profiles",session,"profilesPath");
        check("mods",ping,"modsPath");
        check("overwrite",ping,"overwrite");
    }
    auto owner=identity(peer);
    owner.update({{"instanceId",field(session,"instanceId")},{"serverBootId",field(session,"serverBootId")}});
    Json row{{"kind","mo2"},{"identity",owner},{"target",target.id},{"profile",field(ping,"profile",256)},
             {"idle",false},{"reserved",ping.value("environmentReserved",Json(nullptr))}};
    const auto block=[&](const char* reason){row["reason"]=reason;return row;};
    if(session.at("mo2ClosePending")!=false) return block("managerClosing");
    if(!session.at("mutation").is_null()) return block("managerMutation");
    if(ping.at("environmentReserved")!=false) return block("environmentReserved");
    if(ping.at("busyKnown")!=true || !ping.at("busy").is_null()) return block("managerBusy");
    if(ping.at("programsActive")!=false) return block("programsActive");
    if(ping.at("dialogsActive")!=false) return block("dialogsActive");
    if(ping.at("researchActive")!=false) return block("researchActive");
    if(!ping.contains("downloadActivity") || features.value("downloadActivity","")!="mo2-download-state/1")
        return block("downloadsUnknown");
    const auto& d=ping.at("downloadActivity");
    if(!d.is_object() || d.value("schema","")!="mo2-download-state/1") return block("downloadsUnknown");
    if (d.value("state","")!="idle" || !d.contains("closeBlocked") || d.at("closeBlocked")!=false) {
        if(d.value("state","")=="settling") return block("downloadsSettling");
        return block(d.value("state","")=="busy"?"downloadsActive":"downloadsUnknown");
    }
    same(owner,d,{"instanceId","serverBootId"});
    const auto tick=GetTickCount64();
    require(number(d,"pid")==peer.pid && d.at("birth").is_number_integer() &&
            d.at("birth").dump()==peer.birth && d.at("updatedTickMs").is_number_integer() &&
            d.at("updatedTickMs")>0 && d.at("seq").is_number_integer() && d.at("seq")>0,
            "unknownDownloadState");
    auto seen=d.at("updatedTickMs").get<std::uint64_t>();
    if (tick<seen || tick-seen>5000) return block("downloadsStale");
    row["downloadEpoch"]=d.at("seq");
    row["idle"]=true;
    return row;
}

Json checkLaunch(const Target& target,const Json& binding,const Json& manager,const Json& record,const launch::Peer& game) {
    const auto& m=manager.at("identity");
    same(binding,m,{"instanceId","serverBootId"});
    same(binding,manager,{"profile"});
    require(manager.at("reserved")==true && manager.at("reason")=="environmentReserved","leaseUnavailable");
    same(binding,record,{"operationId","serverBootId"});
    require(record.at("route")=="/run" && record.at("terminal")==true && record.at("state")=="succeeded" &&
            field(record,"callerRunId")==field(binding,"run"),"unconfirmedRun");
    const auto& launch=record.at("launch");
    same(binding,launch,{"instanceId","serverBootId","operationId","leaseId","profile"});
    require(field(launch,"callerRunId")==field(binding,"run") &&
            field(launch,"operationRecordId")==field(record,"id") && launch.at("gameAlive")==true,"unconfirmedLaunch");
    const auto& loader=launch.at("process");
    const auto& children=launch.at("gameChildren");
    require(children.is_array() && children.size()==1,"ambiguousChild");
    const auto& child=children.at(0);
    const auto start=decimal(loader,"creationTimeText"), born=decimal(child,"creationTimeText");
    require(loader.at("role")=="loader" && loader.at("evidence")=="startApplicationHandle" &&
            child.at("role")=="game" && child.at("evidence")=="parentChain" && child.at("alive")==true &&
            number(child,"parentPid")==number(loader,"pid") && number(child,"pid")!=number(loader,"pid") &&
            decimal(m,"creationTimeText")<=start && start<=born,"unrelatedGame");
    const auto expectedLoader=target.game.parent_path()/(target.edition=="se"?L"skse64_loader.exe":L"sksevr_loader.exe");
    require(samePath(launch::wide(field(loader,"path",32767)),expectedLoader) &&
            samePath(launch::wide(field(child,"path",32767)),target.game) && samePath(game.image,target.game) &&
            number(child,"pid")==game.pid && field(child,"creationTimeText")==game.birth,"gameChanged");
    return {{"launchKey",field(launch,"key",128)},{"manager",manager},{"game",identity(game)},
            {"loaderPid",number(loader,"pid")},{"loaderBirth",field(loader,"creationTimeText")}};
}

Bridge::Bridge(Target target,launch::Peer manager):target_(std::move(target)),manager_(std::move(manager)) {
    require(target_.provider=="mo2" && samePath(target_.manager,manager_.image) &&
            target_.port && target_.port<=65535,"invalidManager");
}

Json Bridge::read(const std::wstring& route) const {
    const auto began=std::chrono::steady_clock::now();
    require(launch::identity(manager_.pid)==manager_,"managerChanged");
    verifyPort(target_.port,manager_.pid);
    Http client(WinHttpOpen(L"SkyrimLaunchQueue/0.8.0",WINHTTP_ACCESS_TYPE_NO_PROXY,nullptr,nullptr,0));
    require(WinHttpSetTimeouts(client.value,500,800,1300,1500)!=FALSE,"timeoutSetup");
    Http server(WinHttpConnect(client.value,L"127.0.0.1",static_cast<INTERNET_PORT>(target_.port),0));
    Http request(WinHttpOpenRequest(server.value,L"GET",route.c_str(),nullptr,WINHTTP_NO_REFERER,
                                   WINHTTP_DEFAULT_ACCEPT_TYPES,WINHTTP_FLAG_ESCAPE_DISABLE));
    DWORD disable=WINHTTP_DISABLE_REDIRECTS|WINHTTP_DISABLE_COOKIES|WINHTTP_DISABLE_AUTHENTICATION;
    require(WinHttpSetOption(request.value,WINHTTP_OPTION_DISABLE_FEATURE,&disable,sizeof(disable))!=FALSE,"httpPolicy");
    const auto header=observer(target_);
    require(WinHttpSendRequest(request.value,header.c_str(),static_cast<DWORD>(header.size()),nullptr,0,0,0) &&
            WinHttpReceiveResponse(request.value,nullptr),"bridgeUnavailable");
    DWORD status=0,length=sizeof(status);
    require(WinHttpQueryHeaders(request.value,WINHTTP_QUERY_STATUS_CODE|WINHTTP_QUERY_FLAG_NUMBER,
            nullptr,&status,&length,nullptr) && status==200,"bridgeNotReady");
    wchar_t permission[32]{};
    length=sizeof(permission);
    require(WinHttpQueryHeaders(request.value,WINHTTP_QUERY_CUSTOM,L"X-Bridge-Access",permission,&length,nullptr)
            && std::wstring(permission)==L"observer","observerAccess");
    std::string output;
    for(;;) {
        char block[8192];
        DWORD n=0;
        require(WinHttpReadData(request.value,block,sizeof(block),&n)!=FALSE &&
                output.size()+n<=1024*1024 && std::chrono::steady_clock::now()-began<std::chrono::seconds(4),
                "bridgeResponse");
        if (!n) break;
        output.append(block,n);
    }
    require(launch::identity(manager_.pid)==manager_,"managerChanged");
    return parse(output);
}
Json Bridge::status() const {return managerStatus(target_,manager_,read(L"/session?include=ping"));}
Json Bridge::proof(const Json& binding) const {
    auto route=L"/launch/status?operationId="+encode(field(binding,"operationId"))+
               L"&expectedInstance="+encode(field(binding,"instanceId"))+
               L"&expectedServerBootId="+encode(field(binding,"serverBootId"))+
               L"&expectedProfile="+encode(field(binding,"profile"))+L"&leaseId="+encode(key(binding,"leaseId"));
    const auto before=status();
    const auto data=read(route);
    const auto pid=number(data.at("launch").at("gameChildren").at(0),"pid");
    auto result=checkLaunch(target_,binding,before,data,launch::identity(pid));
    require(before==status() && identity(launch::identity(pid))==result.at("game"),"launchChanged");
    return result;
}
} // namespace queue
