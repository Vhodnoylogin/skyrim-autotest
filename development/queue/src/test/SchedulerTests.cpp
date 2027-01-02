#include "Harness.h"

namespace {
using namespace sample;

void cycle() {
    Harness f;
    Test t,b;
    CHECK(f.command(request("hello")).at("bridgeAdmission")==admissionSchema);
    auto old=t.msg("request");old["version"]="0.7.0"; f.command(old,"versionMismatch");
    CHECK(parse(f.broker->dispatch(f.user,R"({"op":"x","op":"y"})")).at("error")=="duplicateKey");
    auto ticket=f.own(t,"request").at("ticket");
    CHECK(ticket.at("state")=="ready" && ticket.at("sequence")==1);
    CHECK(f.own(t,"request").at("ticket")==ticket);
    auto wrong=t.msg("request");wrong["spec"]["requester"]="other";
    f.command(wrong,"ticketConflict");
    f.own(t,"status","ticketUnavailable",{{"ownerKey",b.owner}});
    wrong=t.msg("delegate");wrong["delegation"]["creationTimeText"]=std::to_string(f.clock+1);
    f.command(wrong,"invalidPeerBirth");
    f.acquire(t);
    f.own(t,"release","bridgeFinishRequired");
    f.own(t,"cancel","cannotCancel");
    f.own(t,"bind","bridgeNotReady");
    f.start(t);
    CHECK(f.signal(t,"Check")["resourceId"]==nullptr);
    f.own(t,"delegate","alreadyDelegated");
    f.signal(t,"Ready","claimRequired");
    f.signal(t,"Finish","claimRequired");
    f.signal(t,"Claim");
    f.signal(t,"Claim","claimNotPending");
    f.own(t,"abandon","claimAlreadyGranted");
    f.own(t,"release","bridgeFinishRequired");
    CHECK(f.signal(t,"Check")["phase"]=="claimed");
    f.signal(t,"Game","bridgeNotReady");
    f.signal(t,"Ready");
    f.signal(t,"Ready","claimRequired");
    CHECK(f.signal(t,"Check")["phase"]=="ready");
    f.game(t);
    f.own(t,"bind","bridgeNotReady");
    f.signal(t,"Game");
    f.signal(t,"Finish","gameStillBound");
    auto live=f.signal(t,"Check");
    CHECK(live["phase"]=="running" && live["launchKey"]==t.launchKey && live["leaseId"]==t.lease);
    f.signal(t,"Game","bridgeNotReady");
    f.own(t,"release","bridgeFinishRequired");
    auto bind=t.binding();bind["operationId"]=t.op;
    f.own(t,"bind","bindingMismatch",{{"binding",bind}});
    const Json script{{"id","A"},{"session","one"},{"run","run"},{"steps",Json::array({1,2})}};
    Json permit{{"protocol",launch::protocol},{"version",launch::version},{"op","authorize"},
        {"nonce",launch::randomId()},{"commandId","A"},{"digest",launch::sha256(script.dump())},
        {"run","run"},{"session","one"},{"generation",1u},{"index",0},{"modifies",false}};
    auto issue=[&](const char* why=nullptr){f.own(t,"permit",why,{{"command",script}});};
    issue("noBoundLaunch");
    f.call(t.player,permit,"wrongRun");
    f.own(t,"bind"); f.own(t,"bind");
    f.command(permit,"wrongGameProcess");
    auto other=t.player; other.image=L"D:\\Elsewhere\\Game.exe"; f.call(other,permit,"wrongGameProcess");
    other=t.player; other.birth="1";f.call(other,permit,"wrongGameProcess");
    CHECK(f.call(t.player,permit)["permit"]["request"]==permit);
    wrong=permit;wrong["nonce"]=launch::randomId();f.call(t.player,wrong,"sessionChanged");
    permit["modifies"]=true;
    f.call(t.player,permit,"writeNotPermitted");
    issue();
    wrong=permit;wrong["digest"]=launch::sha256("other");f.call(t.player,wrong,"writeNotPermitted");
    f.call(t.player,permit);f.call(t.player,permit,"permissionConsumed");
    issue();f.call(t.player,permit,"permissionConsumed");
    wrong=script;wrong["steps"][0]=9;f.own(t,"permit","commandConflict",{{"command",wrong}});
    permit["index"]=1;f.call(t.player,permit);
    f.signal(t,"Exited","wrongLaunch",{{"launchKey","other"}});
    const auto exit=f.signal(t,"Exited");
    CHECK(exit.at("phase")=="ready" && exit.at("launchKey").is_null() && exit.at("lastExitedLaunchKey")==t.launchKey);
    CHECK(f.signal(t,"Check")==exit);
    f.signal(t,"Exited","wrongLaunch");
    f.call(t.player,permit,"wrongRun");
    f.signal(t,"Game","replayedLaunch");
    const auto former=t;
    f.game(t);
    f.signal(t,"Game","replayedLaunch",{{"game",identity(former.player)},{"loaderBirth",std::to_string(former.loaderBirth)}});
    f.signal(t,"Game","replayedLaunch",{{"launchKey",former.launchKey}});
    f.signal(t,"Game","replayedLaunch",{{"binding",former.binding()}});
    f.signal(t,"Game");f.own(t,"bind");
    f.call(former.player,permit,"wrongGameProcess");
    f.call(t.player,permit,"writeNotPermitted");
    issue();
    f.clock+=61*second;f.call(t.player,permit,"permissionExpired");
    f.signal(t,"Exited");
    f.signal(t,"Finish","invalidOutcome",{{"outcome","unchecked"}});
    const auto restored=f.signal(t,"Finish");
    CHECK(restored["phase"]=="restored" && f.signal(t,"Check")==restored);
    f.signal(t,"Ready","noActiveAdmission");
    f.signal(t,"Finish","noActiveAdmission");
    f.own(t,"release","restorationRequired",{{"restored",false}});
    f.own(t,"release");f.own(t,"release");
    CHECK(f.signal(t,"Check")["state"]=="closed");
    CHECK(f.command(request("list"))["tickets"].empty());
}

void recovery() {
    Harness f;
    Test t,b;
    f.running(t);
    f.own(b,"request");
    f.restart();
    CHECK(f.own(t,"status")["ticket"]["reason"]=="brokerRestarted");
    CHECK(f.signal(t,"Check")["phase"]=="recovery");
    f.own(t,"heartbeat","noActiveGrant");
    f.own(t,"recover","bridgeFinishRequired");
    f.own(t,"release","notReturnable");
    f.own(b,"acquire","earlierTicket");
    f.signal(t,"Ready","recoveryRequired");
    f.signal(t,"Finish","gameStillBound");
    f.signal(t,"Exited"); f.signal(t,"Finish");
    CHECK(f.own(t,"recover")["ticket"]["outcome"]=="recovered");
    f.claimed(b);
    const auto lost=b;
    f.peers.erase(b.manager.pid);
    CHECK(f.own(b,"status")["ticket"]["reason"]=="bridgeDisconnected");
    f.own(b,"recover","bridgeFinishRequired");
    b.manager.birth=std::to_string(++f.clock);
    f.peers.emplace(b.manager.pid,b.manager);
    f.signal(b,"Check","admissionUnavailable");
    f.own(b,"reconcile","recoveryIdentity");
    b.op=launch::randomId();b.boot=launch::randomId();
    f.own(b,"reconcile");
    f.call(lost.manager,lost.bridge("Finish"),"admissionUnavailable");
    f.signal(b,"Ready","recoveryRequired");
    f.signal(b,"Check","resourceChanged",{{"resourceId",t.resource}});
    f.signal(b,"Finish",nullptr,{{"outcome","persistent"}});
    f.own(b,"recover");
    Test x;
    f.claimed(x);
    f.clock+=65*second;f.own(x,"heartbeat");
    f.clock+=56*second;
    CHECK(f.own(x,"status")["ticket"]["reason"]=="bridgeExpired");
    f.signal(x,"Finish"); f.own(x,"recover");
    Test y;
    f.claimed(y);
    f.clock+=65*second;f.signal(y,"Check");
    f.clock+=56*second;
    CHECK(f.own(y,"status")["ticket"]["reason"]=="heartbeatExpired");
    f.signal(y,"Finish");f.own(y,"recover");
    Test z;
    f.claimed(z);
    CHECK(f.signal(z,"Finish",nullptr,{{"outcome","recovery"}})["state"]=="recovery");
    f.own(z,"recover","bridgeFinishRequired");
    f.signal(z,"Finish");f.own(z,"recover");
}
}
int main() {
    try {cycle();recovery();std::cout<<sample::count<<" administrative lifecycle assertions passed\n";}
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
