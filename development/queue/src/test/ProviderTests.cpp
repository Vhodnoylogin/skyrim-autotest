#include "Harness.h"

namespace {
using namespace sample;
void configuration() {
    const Json entry{{"id","flat"},{"edition","se"},{"provider","mo2"},{"resource","shared-se"},
                     {"manager","D:/Missing Manager/Manager.exe"}};
    auto config=[&](Json row){
        return targets({{"schema","launch-targets/2"},{"targets",Json::array({std::move(row)})}});
    };
    auto registry=config(entry);
    CHECK(registry.size()==1 && registry[0].resource=="shared-se");
    for(const auto& bad:{Json{{"provider","OTHER"}},Json{{"resource","../files"}},Json{{"port",8123}},
                         Json{{"storage","bad"}},Json{{"game","bad"}},Json{{"edition","next"}},
                         Json{{"manager","D:/host/../game.exe"}},Json{{"manager","unknown"}}}) {
        auto row=entry;row.update(bad);
        try {config(row);throw std::runtime_error("bad config accepted");}
        catch(const Refusal&){++count;}
    }
    // A nonexistent installation is sufficient for an administrative turn.
    // Only a real registered IPC peer can subsequently claim the resource.
    Harness f;
    f.registry=registry;
    f.restart();
    Test a;
    f.acquire(a);
    a.manager.birth=std::to_string(++f.clock);f.peers[a.manager.pid]=a.manager;
    f.own(a,"delegate","wrongManager");
    f.own(a,"abandon");
    auto b=vr();b.access="background";
    f.own(b,"request","badAccess");
    b.access="interactive";
    f.own(b,"request","unknownTarget");
    f.own(a,"request","wrongFields",{{"spec",entry}});
    Test waiting;
    f.own(waiting,"request"); f.registry[0].resource="changed"; f.restart();
    f.own(waiting,"acquire","registrationChanged"); f.own(waiting,"cancel");
}
void binding() {
    Harness f;
    Test t;
    f.acquire(t);
    t.manager.birth=std::to_string(f.clock-1);
    f.own(t,"delegate","preexistingManager");
    auto wrong=t.msg("delegate");
    wrong["delegation"]["creationTimeText"]=f.clock;
    f.command(wrong,"stringRequired");
    f.start(t);
    auto other=t.manager;
    other.birth=std::to_string(f.clock+1);
    f.call(other,t.bridge("Claim"),"admissionUnavailable");
    other=t.manager;other.image=L"D:\\Foreign\\Manager.exe";
    f.call(other,t.bridge("Claim"),"admissionUnavailable");
    f.command(t.bridge("Claim"),"admissionUnavailable");
    f.signal(t,"Claim","wrongFields",{{"ownerKey",t.owner}});
    f.signal(t,"Claim","wrongFields",{{"target","flat"}});
    f.signal(t,"Claim","invalidKey",{{"resourceId",std::string(64,'Z')}});
    for(auto name:{"serverBootId","instanceId","operationId"})
        f.signal(t,"Claim","admissionMismatch",{{name,"other"}});
    f.signal(t,"Claim");
    f.signal(t,"Ready","resourceChanged",{{"resourceId",std::string(64,'0')}});
    f.signal(t,"Ready","invalidKey",{{"leaseId","123"}});
    f.signal(t,"Ready");f.game(t);
    auto game=t.bridge("Game");
    for(auto name:{"profile","leaseId","serverBootId","instanceId"}) {
        auto change=game;
        change["binding"][name]="different";
        f.call(t.manager,change,"changedLease");
    }
    for(auto name:{"path","pid","creationTimeText"}) {
        auto change=game;change.at("game").erase(name);
        f.call(t.manager,change,"wrongFields");
    }
    f.signal(t,"Game","invalidGameProof",{{"loaderBirth",t.player.birth+"0"}});
    f.signal(t,"Game","invalidGameProof",{{"loaderPid",t.player.pid}});
    f.signal(t,"Game","stringRequired",{{"loaderBirth",f.clock}});
    f.signal(t,"Game","wrongFields",{{"modlist",Json::array()}});
    f.signal(t,"Game");
    f.own(t,"bind");
    const auto pub=f.command(request("list")).dump();
    for(auto s:{t.owner,t.instance,t.boot,t.op,t.resource,t.lease,t.launchKey,t.launchId,t.profile})
        CHECK(pub.find(s)==pub.npos);
    const auto privateRow=f.own(t,"status").at("ticket");
    CHECK(privateRow.at("bound").at("game")==identity(t.player));
    CHECK(!privateRow.contains("nonce") && !privateRow.contains("closedLaunches"));
    auto b=vr(); f.ready(b);
    auto fake=b.bridge("Game");fake["game"]=identity(t.player);
    f.call(b.manager,fake,"invalidGameProof");
    f.signal(b,"Finish");f.own(b,"release");
    f.signal(t,"Exited");f.signal(t,"Finish");f.own(t,"release");
}
}
int main() {
    try {configuration();binding();std::cout<<sample::count<<" delegation and identity assertions passed\n";}
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
