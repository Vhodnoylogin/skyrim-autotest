#include "Resources.h"
#include "WindowsHost.h"
#include <iostream>
#include <algorithm>
#include <chrono>
#include <thread>

namespace {
using namespace queue;
namespace fs=std::filesystem;
int checks=0;
void check(bool ok,int n) {
    if(!ok) throw std::runtime_error("resource assertion line "+std::to_string(n));
    ++checks;
}
#define CHECK(x) check((x),__LINE__)
struct Request {
    std::string id=launch::randomId(),key=launch::randomId()+launch::randomId();
    Json spec,bind;
    explicit Request(std::string edition,std::string access="interactive") {
        spec={{"target",edition},{"edition",edition},{"mode",edition=="se"?"flat":"virtual"},
              {"requester","test-"+edition},{"access",access},{"handoff",true}};
        bind={{"profile","Autotest-test"},{"leaseId",launch::randomId()},{"operationId","first"},
              {"run","same-run"},{"instanceId",edition},{"serverBootId","boot"}};
    }
    Json operator()(const std::string& op,Json payload={}) const {
        Json msg={{"protocol",launch::protocol},{"version",launch::version},{"op",op},{"id",id},{"ownerKey",key}};
        if(op=="request") msg["spec"]=spec;
        if(op=="release" || op=="recover") msg["restored"]=true;
        if(op=="bind") msg["binding"]=bind;
        if(!payload.is_null()) msg.update(payload);
        return msg;
    }
};
struct Host final:Provider {
    Tick time=134001234567891231;
    bool isolated=true,complete=true;
    Json rows=Json::array();
    std::string seStore="se";
    launch::Peer se{1212,std::to_string(time+2),L"D:\\Test\\SkyrimSE.exe"};
    launch::Peer vr{1313,std::to_string(time+3),L"D:\\Test\\SkyrimVR.exe"};
    Json manager(const std::string& e) const {
        return {{"kind","mo2"},{"target",e},{"resourceTarget",e},{"idle",true},{"profile","Original"},
                {"identity",{{"pid",e=="se"?100:200},{"instanceId",e},{"serverBootId","boot"},
                             {"creationTimeText",std::to_string(time+1)}}}};
    }
    Json resources(const Json& s) override {
        const auto target=field(s,"target");
        return {{"isolated",isolated},{"keys",{{"profiles",target=="se"?seStore:target}}}};
    }
    Observation scan() override {
        Observation result{complete,time,rows};
        for (auto name:{"se","vr"}) result.resources[name]=resources({{"target",name}});
        return result;
    }
    void validateTarget(const Json& spec) override {require(spec.at("target")==spec.at("edition"),"unknownTarget");}
    Json proof(const Json& spec,const Json& bind) override {
        auto e=field(spec,"edition");
        auto target=manager(e);
        return {{"manager",target},{"game",identity(e=="se"?se:vr)},{"launchKey",e+field(bind,"operationId")}};
    }
};
void vortexHistory(const fs::path& db) {
    Host host;
    auto broker=std::make_unique<Scheduler>(db,host,[&]{return host.time;});
    auto peer=launch::self();
    Json history{{"protocol",launch::protocol},{"version",launch::version},{"op","history"},{"source","vortex"},{"before",0}};
    const std::vector<Target> targets{{"vortex-se","se","vortex","D:/Vortex/Vortex.exe","D:/SE/SkyrimSE.exe",{},0,0},
                                      {"vortex-vr","vr","vortex","D:/Vortex/Vortex.exe","D:/VR/SkyrimVR.exe",{},0,0}};
    auto sample=[&](Json rows) {
        annotateVortex(rows,targets);
        return Observation{true,host.time,rows};
    };
    auto record=[&](unsigned pid,unsigned parent,Tick born,std::string path) {
        return Json{{"kind","vortex"},{"pid",pid},{"parentPid",parent},
                    {"identity",{{"pid",pid},{"path",path},{"creationTimeText",std::to_string(born)}}}};
    };
    const auto root=record(41,3,host.time-300,"D:\\Vortex\\Vortex.exe");
    const auto child=record(42,41,host.time-200,"D:\\Vortex\\vortex.EXE");
    const auto separate=record(55,3,host.time-100,"D:\\Other\\Vortex.exe");
    const auto first=sample(Json::array({root,child,separate}));
    CHECK(first.rows[0]["registeredTargets"].size()==2 && first.rows[0]["processRole"]=="rootCandidate");
    CHECK(first.rows[1]["processRole"]=="child" && first.rows[1]["parentCreationTimeText"]==root["identity"]["creationTimeText"]);
    CHECK(first.rows[2]["registeredTargets"].empty());
    CHECK(broker->recordVortex(first));
    CHECK(broker->recordVortex(first));
    auto query=[&](){return broker->call(peer,history).at("rows");};
    auto rows=query();
    CHECK(rows.size()==3 && rows[0].at("firstAbsent")==nullptr && rows[1].at("processRole")=="child");
    for(const auto& r:rows) {
        CHECK(!r.at("launchVerified").get<bool>() && r.at("serverBootId").is_null() && r.at("profile").is_null());
        CHECK(r.at("firstObserved")==std::to_string(host.time));
    }
    host.time+=6*second;
    CHECK(!broker->recordVortex(first) && !broker->recordVortex({false,host.time,Json::array()}));
    CHECK(query()==rows);
    auto replacement=record(41,3,host.time-1,"D:\\Vortex\\Vortex.exe");
    auto other=sample(Json::array({child,replacement}));
    CHECK(other.rows[0]["processRole"]=="unresolved");
    CHECK(broker->recordVortex(other));
    rows=query();
    CHECK(rows.size()==4 && !rows[3].at("firstAbsent").is_null() && rows[0].at("firstAbsent").is_null());
    CHECK(rows[2].at("processRole")=="child" && rows[2].at("lastObserved")==std::to_string(host.time));
    broker.reset();
    broker=std::make_unique<Scheduler>(db,host,[&]{return host.time;});
    CHECK(query()==rows);
    host.time+=second;
    CHECK(broker->recordVortex(sample(Json::array())));
    rows=query();
    CHECK(rows[0].at("firstAbsent")==std::to_string(host.time));
    history["before"]=rows[1].at("sequence");
    CHECK(query().size()==2);
    history["rows"]=first.rows;
    CHECK(broker->call(peer,history).at("ok")==false);
}
void examine(const fs::path& db) {
    Host host;
    auto broker=std::make_unique<Scheduler>(db,host,[&]{return host.time;});
    auto peer=launch::self();
    auto rpc=[&](Json msg) {return parse(broker->dispatch(peer,msg.dump()));};
    auto ok=[&](Json msg) {
        auto r=rpc(msg);
        if(!r.at("ok").get<bool>()) throw std::runtime_error(field(msg,"op")+" "+r.dump());
        ++checks;
        return r;
    };
    const Json steam{{"kind","steamvr"},{"pid",991},{"idle",false},{"verifiedRuntime",true}};
    const Json list{{"protocol",launch::protocol},{"version",launch::version},{"op","list"}};
    Request vr("vr"),se("se","background"),interactive("se"),benchmark("se","benchmark");
    auto unknown=se("request"); unknown["spec"]["storage"]="ignore";
    CHECK(rpc(unknown)["error"]=="wrongFields");
    unknown=vr("request"); unknown["spec"]["access"]="background";
    CHECK(rpc(unknown)["error"]=="badAccess");
    host.rows=Json::array({steam});
    const auto opening=ok(vr("request"));
    if (opening.at("ticket").value("resource","")!="steamVR") throw std::runtime_error(opening.dump());
    CHECK(ok(se("request"))["ticket"]["state"]=="ready");
    CHECK(ok(list)["processes"].at(0)==steam);
    host.rows[0].erase("verifiedRuntime");
    CHECK(rpc(se("acquire"))["resource"]=="unverifiedSteamVR");
    host.rows=Json::array({steam});host.complete=false;
    CHECK(rpc(se("acquire"))["error"]=="unknownHost");
    host.complete=true;
    ok(se("acquire"));
    ok(se("bind"));
    host.rows.clear();
    ok(vr("acquire"));ok(vr("bind"));
    CHECK(ok(list)["tickets"].size()==2);
    // An identical user run ID cannot confer authority over the other process.
    Json permit{{"op","authorize"},{"protocol",launch::protocol},{"version",launch::version},
                {"run","same-run"},{"session","A"},{"commandId","measure"},{"generation",1u},
                {"index",0},{"nonce",launch::randomId()},{"modifies",false},{"digest",launch::sha256("test")}};
    CHECK(rpc(permit)["error"]=="wrongGameProcess");
    peer=host.se;
    CHECK(ok(permit)["permit"]["launchKey"]=="sefirst");
    peer=host.vr;
    permit["nonce"]=launch::randomId();
    CHECK(ok(permit)["permit"]["launchKey"]=="vrfirst");
    Json otherGame{{"kind","game"},{"resourceTarget","vr"},{"identity",identity(host.vr)}};
    host.rows={steam,host.manager("vr"),otherGame};
    host.rows[2]["identity"]["creationTimeText"]="134001234567891288";
    CHECK(rpc(se("release"))["error"]=="returnNotQuiescent");
    host.rows[2]=otherGame;
    host.rows[1]["identity"]["serverBootId"]="unrelated";
    CHECK(rpc(se("release"))["error"]=="returnNotQuiescent");
    host.rows={steam,otherGame};
    CHECK(rpc(se("release"))["error"]=="returnNotQuiescent");
    host.rows={steam,host.manager("vr"),otherGame};
    Json command{{"id","one"},{"session","A"},{"run","same-run"}};
    host.seStore="new";
    CHECK(rpc(vr("permit",{{"command",command}}))["error"]=="resourcesChanged");
    host.seStore="se";
    ++host.se.pid;
    CHECK(rpc(se("permit",{{"command",command}}))["error"]=="launchChanged");
    se.bind["operationId"]="restart";
    ok(se("bind"));
    CHECK(rpc(vr("release"))["error"]=="returnNotQuiescent");
    ok(se("release"));
    host.rows.clear();
    ok(vr("release"));
    host.rows=Json::array({steam});
    CHECK(ok(interactive("request"))["ticket"]["resource"]=="foregroundInput");
    Request bypass("se","background");
    CHECK(ok(bypass("request"))["ticket"]["state"]=="ready");
    host.rows.clear();
    CHECK(rpc(bypass("acquire"))["blockingTicket"]==interactive.id);
    host.rows=Json::array({steam});
    ok(bypass("acquire"));ok(bypass("release"));
    ok(interactive("cancel"));
    CHECK(ok(benchmark("request"))["ticket"]["resource"]=="performance");
    ok(benchmark("cancel"));
    Request a("se","background"),b("se","background"),c("vr"),d("se","background");
    ok(a("request"));ok(a("acquire"));ok(c("request"));ok(b("request"));ok(d("request"));
    CHECK(rpc(b("acquire"))["blockingTicket"]==a.id);
    host.rows={steam,host.manager("se")};
    ok(a("offer",{{"next",b.id},{"restored",true},{"ownershipConfirmed",true}}));
    CHECK(ok(b("status"))["ticket"]["offerFrom"]==a.id);
    host.rows[0]["pid"]=995;
    const auto transfer=ok(b("acquire"))["ticket"];
    CHECK(transfer["incoming"]==Json::array({host.manager("se")}));
    host.rows=Json::array({steam});
    ok(b("release"));ok(d("acquire"));
    host.time+=121*second;
    CHECK(ok(d("status"))["ticket"]["state"]=="recovery");
    ok(d("recover"));
    host.rows.clear();
    ok(c("acquire"));
    Request e("se","background");
    host.seStore="vr";
    CHECK(ok(e("request"))["ticket"]["resource"]=="profiles");
    ok(e("cancel"));
    host.seStore="se";host.isolated=false;
    Request f("se","background");
    CHECK(ok(f("request"))["ticket"]["resource"]=="unverifiedStorage");
    ok(f("cancel"));
    host.isolated=true;
    Request g("se","background");
    ok(g("request"));host.seStore="replaced";
    CHECK(rpc(g("acquire"))["error"]=="resourcesChanged");
    host.seStore="se";
    CHECK(rpc(g("acquire"))["resource"]=="managerStartup");
    host.vr.birth=std::to_string(host.time+3);
    ok(c("bind"));
    ok(g("acquire"));
    broker.reset();
    broker=std::make_unique<Scheduler>(db,host,[&]{return host.time;});
    CHECK(ok(c("status"))["ticket"]["state"]=="recovery");
    CHECK(ok(g("status"))["ticket"]["state"]=="recovery");
    host.rows=Json::array({steam});
    ok(g("recover"));
    Request h("se","background");
    ok(h("request"));ok(h("acquire"));ok(h("release"));
    CHECK(rpc(c("recover"))["error"]=="returnNotQuiescent");
    host.rows.clear();ok(c("recover"));
    CHECK(ok(list)["tickets"].empty());
}
void physical(const fs::path& root) {
    auto make=[&](std::string id,unsigned port) {
        auto dir=root/id;
        fs::create_directories(dir/"root/Data");
        fs::create_directories(dir/"mo2");
        Target target{id,id,"mo2",dir/"mo2/ModOrganizer.exe",dir/"root/game.exe",{},port,port};
        for (const auto* name:{"profiles","mods","overwrite","documents","saves"}) {
            fs::create_directories(dir/name);
            target.storage[name]=dir/name;
        }
        return target;
    };
    auto se=make("se",1000),vr=make("vr",2000);
    auto spec=[](const Target& t) {
        return Json{{"spec",Request(t.edition,t.edition=="se"?"background":"interactive").spec},
                    {"resources",physicalResources(t)}};
    };
    CHECK(resources::overlap(spec(se),spec(vr),true).empty());
    vr.storage["saves"]=se.storage["profiles"]/"shared";
    fs::create_directories(vr.storage["saves"]);
    CHECK(resources::overlap(spec(se),spec(vr),true)=="profiles");
    vr.storage["saves"]=root/"se/PROFILES";
    CHECK(resources::overlap(spec(se),spec(vr),true)=="profiles");
    vr.storage["saves"]=root/"vr/saves";
    vr.wanted=se.port;
    CHECK(resources::overlap(spec(se),spec(vr),true)=="bridgePort");
}
}
// Opt-in during an independently managed Vortex test. The sensor owns no
// tickets and launches nothing. Its entire database is local to this check.
int wmain(int argc,wchar_t** argv) {
    try {
        if(argc==3 && std::wstring_view(argv[1])==L"--watch-vortex") {
            using namespace std::chrono_literals;
            const fs::path image=argv[2];
            CHECK(image.is_absolute() && fs::is_regular_file(image));
            WindowsHost sensor({{"observed","se","vortex",image,image.parent_path()/"SkyrimSE.exe",{},0,0}});
            const auto db=fs::current_path()/"vortex-observations.sqlite3";
            CHECK(!fs::exists(db));
            Scheduler recorder(db,sensor);
            const Json history{{"protocol",launch::protocol},{"version",launch::version},
                               {"op","history"},{"source","vortex"},{"before",0}};
            const auto end=std::chrono::steady_clock::now()+180s;
            bool started=false,ended=false;
            unsigned empty=0;
            for(;std::chrono::steady_clock::now()<end;std::this_thread::sleep_for(500ms)) {
                auto snap=sensor.observeVortex();
                if(!snap.complete) {empty=0;continue;}
                for(const auto& row:snap.rows)
                    CHECK(row.at("registeredTargets")==Json::array({"observed"}));
                CHECK(recorder.recordVortex(snap));
                if(!snap.rows.empty()) {
                    started=true; empty=0;
                    const auto status=sensor.scan();
                    if(status.fresh(now())) {
                        CHECK(std::any_of(status.rows.begin(),status.rows.end(),[](const Json& row){
                            return row.at("kind")=="vortex" && row.at("reason")=="vortexBridgeUnavailable";
                        }));
                    }
                } else if(started && ++empty>=6) {ended=true;break;}
            }
            auto result=recorder.call(launch::self(),history);
            std::cout<<result.dump()<<'\n';
            CHECK(started && ended);
            unsigned roots=0,children=0;
            for(const auto& row:result.at("rows")) {
                CHECK(!row.at("firstAbsent").is_null() && !row.at("launchVerified").get<bool>());
                if(row.at("processRole")=="rootCandidate") ++roots;
                else if(row.at("processRole")=="child") ++children;
            }
            CHECK(roots>=1 && children>=1);
            return 0;
        }
        if (argc==3) {
            Target a{"se","se","mo2",fs::path(argv[1])/"MO2.exe",fs::path(argv[1])/"Game.exe",{},1,1};
            Target b{"vr","vr","mo2",fs::path(argv[2])/"MO2.exe",fs::path(argv[2])/"Game.exe",{},2,2};
            const auto first=physicalResources(a),alias=physicalResources(b);
            CHECK(first.at("keys").at("manager")==alias.at("keys").at("manager"));
            CHECK(first.at("parents")==alias.at("parents"));
            std::cout<<"Verified physical alias and ancestors\n";
            return 0;
        }
        CHECK(argc==1);
        const auto dir=fs::current_path()/("resources-"+launch::randomId());
        CHECK(fs::create_directory(dir));
        vortexHistory(dir/"vortex.sqlite3");
        examine(dir/"test.sqlite3");
        physical(dir);
        CHECK(dir.parent_path()==fs::current_path() && dir.filename().native().starts_with(L"resources-"));
        fs::remove_all(dir);
        std::cout<<checks<<" resource assertions passed\n";
    } catch (const std::exception& ex) {std::cerr<<ex.what()<<'\n';return 1;}
}
