#include "WindowsHost.h"
#include "Display.h"
#include "Client.h"
#include <windows.h>
#include <iostream>

namespace {
using namespace queue;
unsigned checks=0;
void check(bool condition,int line) {
    ++checks;
    if (!condition)throw std::runtime_error("assertion at "+std::to_string(line));
}
#define CHECK(value) check((value),__LINE__)

template<typename F> void denied(F f) {
    try {f();} catch(...) {++checks;return;}
    throw std::runtime_error("unexpected acceptance");
}

void run() {
    const Json flat{{"provider","mo2"},{"edition","se"},{"id","se-test"},
        {"manager","D:/Private/ModOrganizer.exe"},{"game","D:/Private/game/SkyrimSE.exe"},
        {"port",8970},{"wanted",8970},{"steamVR",nullptr}};
    const Json vr{{"provider","mo2"},{"edition","vr"},{"id","vr-test"},
        {"manager","D:/Private/VR/ModOrganizer.exe"},{"game","D:/Private/game/SkyrimVR.exe"},
        {"port",8971},{"wanted",8970},{"steamVR","D:/Private/SteamVR"}};
    const Json vortex{{"provider","vortex"},{"edition","vr"},{"id","vortex-test"},
        {"manager","D:/Private/Vortex.exe"},{"game","D:/Private/game/SkyrimVR.exe"}};
    const Json config{{"schema","launch-targets/1"},{"targets",Json::array({flat,vr,vortex})}};
    auto parsed=targets(config);
    CHECK(parsed.size()==3 && parsed[0].manager.native()==L"D:\\Private\\ModOrganizer.exe");
    CHECK(parsed[1].port==8971 && parsed[1].wanted==8970 && parsed[2].provider=="vortex");
    for(auto path:{"test/ModOrganizer.exe","D:ModOrganizer.exe","D:/a/../ModOrganizer.exe",
                   "D:/a/./ModOrganizer.exe","C:/bad:alias/ModOrganizer.exe","D:/a/skyrim.exe",
                   "//local/share/ModOrganizer.exe","d:/private/vr/modorganizer.exe"}) {
        auto altered=config;
        altered["targets"][0]["manager"]=path;
        denied([&]{targets(altered);});
    }
    for(auto change: {Json{{"steamVR","D:/Private/SteamVR"}}, Json{{"id","vr-test"}},
                Json{{"port",0}},Json{{"wanted",65536}},Json{{"provider","unverified"}},
                Json{{"unexpected",true}},Json{{"game","D:/Private/game/SkyrimVR.exe"}}}) {
        auto altered=config;
        altered["targets"][0].update(change);
        denied([&]{targets(altered);});
    }
    Target t{"Test","se","mo2",L"D:\\Private\\ModOrganizer.exe",L"D:\\Private\\game\\SkyrimSE.exe",{},8970,8970};
    const launch::Peer manager{1200,"134001234567891231",t.manager}, game{200,"134001234567891239",t.game};
    Json download{{"schema","mo2-download-state/1"},{"instanceId","i"},{"serverBootId","b"},
                  {"birth",134001234567891231ULL},{"pid",1200},{"updatedTickMs",GetTickCount64()},
                  {"state","idle"},{"closeBlocked",false},{"seq",9}};
    Json ping{{"profile","copy"},{"game","SkyrimSE"},{"ok",true},{"busyKnown",true},{"busy",nullptr},
              {"environmentReserved",false},{"programsActive",false},{"dialogsActive",false},{"researchActive",false},
              {"downloadActivity",download}};
    Json caps{{"operationLookup","route-operation/1"},{"launchBinding","lease-process/1"},
              {"launchStatus","bound-launch/1"},{"environmentReservation","manager-reservation/1"},
              {"observerAccess",true},{"downloadActivity","mo2-download-state/1"}};
    Json s{{"mo2Pid",manager.pid},{"mo2CreationTimeText",manager.birth},{"instanceId","i"},{"serverBootId","b"},
           {"mo2ClosePending",false},{"mutation",nullptr},{"capabilities",caps},{"ping",ping}};
    CHECK(registeredRuntime(parsed,L"D:/Private/SteamVR/bin/win64/vrserver.exe"));
    CHECK(registeredRuntime(parsed,L"D:/PRIVATE/SteamVr/bin/vrwebhelper/win64/VRWEBHELPER.EXE"));
    CHECK(!registeredRuntime(parsed,L"D:/Private/SteamVR/vrserver.exe"));
    CHECK(!registeredRuntime(parsed,L"D:/Other/SteamVR/bin/win64/vrserver.exe"));
    CHECK(!registeredRuntime(parsed,L"D:/Private/SteamVR/bin/win64/SkyrimVR.exe"));
    const Json bg{{"edition","se"},{"mode","flat"},{"access","background"}};
    const Json steam=Json::array({{{"kind","steamvr"},{"verifiedRuntime",true}}});
    const Json pair{{"manager",identity(manager)},{"game",identity(game)}};
    verifyFocus(bg,steam,pair,42);
    verifyFocus(bg,Json::array(),pair,game.pid);
    for (auto pid:{0u,manager.pid,game.pid}) denied([&] {verifyFocus(bg,steam,pair,pid);});
    auto paths=s;
    auto registered=t;
    registered.storage={{"profiles","D:/Profiles"},{"mods","D:/Mods"},{"overwrite","D:/Out"}};
    paths["profilesPath"]="D:/Profiles";
    paths["ping"].update({{"modsPath","D:/Mods"},{"overwrite","D:/Out"}});
    CHECK(managerStatus(registered,manager,paths).at("idle")==true);
    for (auto& [key,path]:registered.storage) {
        const auto old=path;
        path=L"D:/unrelated";
        denied([&] {managerStatus(registered,manager,paths);});
        path=old;
    }
    auto idle=managerStatus(t,manager,s);
    CHECK(idle.at("idle")==true && idle.at("downloadEpoch")==9);
    for(auto name:{"programsActive","researchActive","dialogsActive","environmentReserved","busyKnown","busy"}) {
        auto d=s;
        d["ping"][name]=name==std::string("busyKnown")?false:true;
        CHECK(managerStatus(t,manager,d)["idle"]==false);
        d["ping"].erase(name);
        denied([&]{require(managerStatus(t,manager,d).at("idle")==true,"busy");});
    }
    auto other=s;
    other["ping"]["downloadActivity"]["updatedTickMs"]=GetTickCount64()+500;
    CHECK(managerStatus(t,manager,other)["reason"]=="downloadsStale");
    other=s;other["ping"]["downloadActivity"]["serverBootId"]="other";
    denied([&]{managerStatus(t,manager,other);});
    other=s;other["ping"]["downloadActivity"]["state"]="settling";
    CHECK(managerStatus(t,manager,other)["reason"]=="downloadsSettling");
    other=s;other["ping"]["downloadActivity"]["closeBlocked"]=true;
    CHECK(managerStatus(t,manager,other)["idle"]==false);
    other=s;other["mutation"]={{"op","mo2Close"}};
    CHECK(managerStatus(t,manager,other)["idle"]==false);
    other=s;other["mo2ClosePending"]=true;
    CHECK(managerStatus(t,manager,other)["idle"]==false);
    for(const auto& [name,value]:caps.items()){
        auto d=s; d["capabilities"].erase(name);
        denied([&]{require(managerStatus(t,manager,d).at("idle")==true,"unsupported");});
    }
    for(auto name:{"mo2CreationTimeText","mo2Pid","serverBootId","instanceId","mutation"}) {
        auto d=s;d.erase(name);
        denied([&]{managerStatus(t,manager,d);});
    }

    s["ping"]["environmentReserved"]=true;
    s["ping"]["programsActive"]=true;
    s["ping"]["busy"]={{"app","test"}};
    const auto row=managerStatus(t,manager,s);
    Json binding{{"instanceId","i"},{"serverBootId","b"},{"leaseId",launch::randomId()},
                 {"profile","copy"},{"run","run1"},{"operationId","op"}};
    Json loader{{"pid",100},{"creationTimeText","134001234567891234"},{"path","D:\\Private\\game\\skse64_loader.exe"},
                {"role","loader"},{"alive",false},{"evidence","startApplicationHandle"}};
    auto child=identity(game);
    child.update({{"role","game"},{"alive",true},{"parentPid",100},{"evidence","parentChain"}});
    Json data=binding;
    data.update({{"process",loader},{"key","b:p1"},{"gameChildren",Json::array({child})},{"gameAlive",true},
                 {"operationRecordId","b:record"},{"callerRunId","run1"}});
    Json rec{{"id","b:record"},{"operationId","op"},{"route","/run"},{"callerRunId","run1"},{"state","succeeded"},
             {"terminal",true},{"serverBootId","b"},{"launch",data}};
    CHECK(checkLaunch(t,binding,row,rec,game)["game"]==identity(game));
    for(auto path:{"/route","/state","/operationId","/serverBootId","/callerRunId","/terminal",
                   "/launch/operationId","/launch/operationRecordId","/launch/instanceId","/launch/serverBootId",
                   "/launch/leaseId","/launch/profile","/launch/gameAlive","/launch/process/path",
                   "/launch/process/creationTimeText","/launch/process/evidence","/launch/gameChildren/0/parentPid",
                   "/launch/gameChildren/0/creationTimeText","/launch/gameChildren/0/pid","/launch/gameChildren/0/path",
                   "/launch/gameChildren/0/evidence","/launch/gameChildren/0/alive"}) {
        auto bad=rec; bad.at(Json::json_pointer(path))="wrong";
        denied([&]{checkLaunch(t,binding,row,bad,game);});
    }
    auto bad=rec;
    bad["launch"]["gameChildren"].push_back(child);
    denied([&]{checkLaunch(t,binding,row,bad,game);});
    auto reused=game;reused.birth="134001234567891240";
    denied([&]{checkLaunch(t,binding,row,rec,reused);});
    denied([&]{checkLaunch(t,binding,idle,rec,game);});
    CHECK(format(nullptr).lines.size()==1);
    Json ticket{{"state","queued"},{"ageMs",60011},{"sequence",11},
                {"spec",{{"mode","flat"},{"target","Sample"},{"requester","Model"}}},
                {"ownerKey","SECRET"},{"leaseId","SECRET"},{"blocker","earlierTicket"}};
    Json view{{"ok",true},{"complete",false},{"tickets",Json::array({ticket})},
              {"processes",Json::array({row,Json{{"kind","vortex"},{"pid",55},{"reason","vortexBridgeUnavailable"}}})}};
    const auto display=format(view);
    CHECK(display.lines.size()==3 && display.lines.at(0).at(4)==L"1m 0s");
    CHECK(display.title.find(L"blocked")!=std::wstring::npos);
    for(const auto& line:display.lines) for(const auto& cell:line) CHECK(cell.find(L"SECRET")==std::wstring::npos);
    const auto file=std::filesystem::current_path()/(launch::randomId()+".json");
    const auto id=newTicket(file);
    denied([&]{newTicket(file);});
    auto secret=ticketCredentials(file);
    CHECK(secret.at("id")==id && field(secret,"ownerKey").size()==64);
    CHECK(std::filesystem::remove(file));
}
} // namespace
int main() {
    try {run();std::cout<<checks<<" manager, dashboard and credential assertions passed\n";}
    catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
