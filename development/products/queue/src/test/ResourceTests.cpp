#include "Harness.h"

namespace {
using namespace sample;
void conflict() {
    Harness f;
    Test a;
    Test same,foreground,performance;
    auto b=vr(),alias=vr();
    foreground.access="interactive";
    performance.access="benchmark";
    alias.target="alias";
    alias.manager.image=L"D:\\Test\\Vortex.exe";
    f.claimed(a);
    f.own(same,"request");
    CHECK(f.own(same,"acquire","earlierTicket")["blockingTicket"]==a.id);
    f.own(same,"cancel");
    f.own(alias,"request");
    CHECK(f.own(alias,"acquire","earlierTicket")["resource"]=="declaredResource");
    f.own(alias,"cancel");
    f.acquire(b);f.start(b);
    const auto denied=f.signal(b,"Claim","resourceReserved",{{"resourceId",a.resource}});
    CHECK(!denied.contains("admission"));
    CHECK(f.signal(b,"Check")["resourceId"].is_null());
    f.signal(b,"Claim");
    f.own(foreground,"request");
    f.own(performance,"request");
    f.own(a,"heartbeat");
    f.signal(a,"Finish",nullptr,{{"outcome","persistent"}});
    f.own(a,"release");
    CHECK(f.own(foreground,"acquire","earlierTicket")["resource"]=="foregroundInput");
    f.own(foreground,"cancel");
    CHECK(f.own(performance,"acquire","earlierTicket")["resource"]=="performance");
    f.signal(b,"Finish"); f.own(b,"release");
    f.own(performance,"acquire");
    f.own(performance,"abandon");
    Test x,y;
    x.target="electron";x.manager.image=L"D:\\Test\\Vortex.exe";
    y=vr();y.target="shared";y.manager.image=x.manager.image;
    f.claimed(x);
    f.own(y,"request");
    CHECK(f.own(y,"acquire","earlierTicket")["resource"]=="manager");
    CHECK(f.command(request("list"))["tickets"][0]["provider"]=="vortex");
    f.signal(x,"Finish");f.own(x,"release");
    f.own(y,"cancel");
}
void collisions() {
    Harness f;
    Test a; auto b=vr();
    b.resource=a.resource;
    f.claimed(a); f.acquire(b);f.start(b);
    f.signal(b,"Claim","resourceReserved");
    f.signal(a,"Finish",nullptr,{{"outcome","recovery"}});
    f.signal(b,"Claim","resourceReserved");
    f.restart();
    CHECK(f.own(b,"status")["ticket"]["state"]=="recovery");
    f.own(b,"abandon");
    f.signal(b,"Claim","noActiveAdmission");
    b=vr();b.resource=a.resource;
    f.acquire(b);f.start(b);
    f.signal(b,"Claim","resourceReserved");
    f.signal(a,"Finish");
    f.signal(b,"Claim","resourceReserved");
    f.own(a,"recover");
    f.signal(b,"Claim");f.signal(b,"Finish");f.own(b,"release");
    CHECK(f.command(request("list"))["tickets"].empty());
}
void offer() {
    Harness f;
    Test a,b,c;
    a.handoff=b.handoff=c.handoff=true;
    f.claimed(a);f.own(b,"request");f.own(c,"request");
    Json proposal{{"ownershipConfirmed",true},{"restored",true},{"next",b.id}};
    f.own(a,"offer","bridgeFinishRequired",proposal);
    f.signal(a,"Finish");
    auto third=proposal;third["next"]=c.id;
    f.own(a,"offer","nonAdjacent",third);
    f.own(a,"offer",nullptr,proposal);
    f.own(b,"acquire","bridgeHandoffRequired");
    f.signal(a,"Handoff","noOffer",{{"next",c.id}});
    f.signal(a,"Handoff",nullptr,{{"next",b.id}});
    f.clock+=6*second;
    f.own(b,"acquire","bridgeHandoffRequired");
    f.own(a,"retract");
    f.own(a,"offer",nullptr,proposal);
    f.own(b,"acquire","bridgeHandoffRequired");
    f.signal(a,"Handoff",nullptr,{{"next",b.id}});
    const auto transferred=f.own(b,"acquire").at("ticket");
    CHECK(transferred.at("incoming")==a.delegation() && !transferred.contains("admission"));
    CHECK(f.own(a,"status")["ticket"]["outcome"]=="handedOff");
    f.own(c,"acquire","earlierTicket");
    b.manager=a.manager;
    b.instance=a.instance;
    f.own(b,"delegate","handoffChanged");
    b.boot=a.boot;
    f.own(b,"delegate");
    f.signal(b,"Ready","claimRequired");
    f.signal(b,"Claim");
    f.signal(b,"Finish");
    f.own(b,"release");
    f.own(c,"acquire");f.own(c,"abandon");
}
}
int main() {
    try {conflict();collisions();offer();std::cout<<sample::count<<" resource and transfer assertions passed\n";}
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
