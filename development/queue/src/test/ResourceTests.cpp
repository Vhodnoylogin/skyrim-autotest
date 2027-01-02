#include "Resources.h"
#include "WindowsHost.h"
#include <iostream>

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
int wmain(int argc,wchar_t** argv) {
    try {
        if (argc==3) {
            Target a{"se","se","mo2",fs::path(argv[1])/"MO2.exe",fs::path(argv[1])/"Game.exe",{},1,1};
            Target b{"vr","vr","mo2",fs::path(argv[2])/"MO2.exe",fs::path(argv[2])/"Game.exe",{},2,2};
            const auto first=physicalResources(a),second=physicalResources(b);
            CHECK(first.at("keys").at("manager")==second.at("keys").at("manager"));
            CHECK(first.at("parents")==second.at("parents"));
            std::cout<<"Verified physical alias and ancestors\n";
            return 0;
        }
        CHECK(argc==1);
        const auto dir=fs::current_path()/("resources-"+launch::randomId());
        CHECK(fs::create_directory(dir));
        examine(dir/"test.sqlite3");
        physical(dir);
        CHECK(dir.parent_path()==fs::current_path() && dir.filename().native().starts_with(L"resources-"));
        fs::remove_all(dir);
        std::cout<<checks<<" resource assertions passed\n";
    } catch (const std::exception& ex) {std::cerr<<ex.what()<<'\n';return 1;}
}
