#include "Queue.h"
#include <iostream>

namespace {
using namespace queue;
int count=0;
void test(bool ok,int line) {
    if(!ok) throw std::runtime_error("assertion "+std::to_string(line));
    ++count;
}
#define CHECK(x) test((x),__LINE__)
struct Fixture final : Provider {
    Tick clock=134001234567891231;
    bool complete=true, stale=false, drift=false;
    int reads=0;
    Json processes=Json::array();
    Json host{{"kind","mo2"},{"target","local"},{"idle",true},{"profile","Original"},
              {"identity",{{"pid",1200},{"creationTimeText","134001234567891233"},{"instanceId","instance"},{"serverBootId","boot"}}}};
    launch::Peer player{2100,"134001234567891239",L"D:\\Sample\\Test.exe"};
    Json evidence{{"manager",host},{"game",identity(player)},{"launchKey","boot:p1"}};
    Observation scan() override {
        ++reads;
        auto result=Observation{complete,stale?clock-6*second:clock,processes};
        if(drift && !processes.empty()) processes.at(0)["profile"]="Changed";
        return result;
    }
    void validateTarget(const Json& spec) override {
        require(spec.at("target")=="local","unknownTarget");
    }
    Json proof(const Json&,const Json& b) override {
        require(b.at("serverBootId")=="boot","changedBoot");
        return evidence;
    }
};
struct Call {
    std::string id=launch::randomId(),secret=launch::randomId()+launch::randomId();
    Json spec{{"requester","Тест"},{"edition","vr"},{"mode","virtual"},{"target","local"},{"handoff",true}};
    Json msg(std::string op,Json payload=Json::object()) const {
        Json j{{"protocol",launch::protocol},{"version",launch::version},{"op",op},{"id",id},{"ownerKey",secret}};
        j.update(payload);
        if(op=="request") j["spec"]=spec;
        return j;
    }
};
void run() {
    Fixture f;
    Call a,b,c;
    const auto path=std::filesystem::current_path()/("queue-"+launch::randomId()+".sqlite3");
    auto broker=std::make_unique<Scheduler>(path,f,[&]{return f.clock;});
    auto peer=launch::self();
    auto rpc=[&](Json j) {
        auto result=parse(broker->dispatch(peer,j.dump()));
        CHECK(result.dump().find(a.secret)==std::string::npos);
        return result;
    };
    auto good=[&](Json j) {
        auto result=rpc(j);
        if(!result.at("ok").get<bool>()) throw std::runtime_error(j.at("op").get<std::string>()+" "+result.dump());
        return result;
    };
    auto refused=[&](Json j,const char* code) {
        auto r=rpc(j);
        if(r.at("ok")!=false || r.at("error")!=code) throw std::runtime_error(std::string(code)+" "+r.dump());
        ++count;
    };
    const Json list{{"op","list"},{"protocol",launch::protocol},{"version",launch::version}};
    const Json restored{{"restored",true}};
    auto wrong=a.msg("request");wrong["version"]="0.6.0";
    refused(wrong,"versionMismatch");
    CHECK(good(list)["tickets"].empty());
    CHECK(parse(broker->dispatch(peer,R"({"op":"x","op":"y"})"))["error"]=="duplicateKey");
    auto ticket=good(a.msg("request")).at("ticket");
    CHECK(ticket["state"]=="ready" && ticket["sequence"]==1);
    CHECK(good(a.msg("request")).at("ticket")==ticket);
    wrong=a.msg("request");wrong["spec"]["requester"]="different";refused(wrong,"ticketConflict");
    wrong=a.msg("status");wrong["ownerKey"]=b.secret;refused(wrong,"ticketUnavailable");
    good(b.msg("request"));good(c.msg("request"));
    refused(b.msg("acquire"),"earlierTicket");
    f.processes=Json::array({Json{{"kind","vortex"}}});
    refused(a.msg("acquire"),"processesPresent");
    f.processes.clear(); f.complete=false;
    refused(a.msg("acquire"),"unknownHost");
    f.complete=true; f.stale=true;
    refused(a.msg("acquire"),"unknownHost");
    f.stale=false;
    good(a.msg("acquire"));good(a.msg("acquire"));
    refused(a.msg("cancel"),"cannotCancel");
    refused(b.msg("acquire"),"earlierTicket");
    refused(a.msg("release",{{"restored",false}}),"restorationRequired");
    auto binding=Json{{"profile","Autotest-run"},{"leaseId",launch::randomId()},{"instanceId","instance"},
                      {"serverBootId","boot"},{"operationId","operation"},{"run","run"}};
    good(a.msg("bind",{{"binding",binding}}));
    const Json command{{"id","A"},{"session","one"},{"run","run"},{"steps",Json::array({1,2})}};
    Json permit{{"protocol",launch::protocol},{"version",launch::version},{"op","authorize"},
        {"nonce",launch::randomId()},{"commandId","A"},{"digest",launch::sha256(command.dump())},
        {"run","run"},{"session","one"},{"generation",1u},{"index",0},{"modifies",false}};
    refused(permit,"wrongGameProcess");
    peer=f.player;
    CHECK(good(permit)["permit"]["request"]==permit);
    wrong=permit;wrong["nonce"]=launch::randomId();refused(wrong,"sessionChanged");
    permit["modifies"]=true;refused(permit,"writeNotPermitted");
    good(a.msg("permit",{{"command",command}}));
    wrong=permit;wrong["digest"]=launch::sha256("other");refused(wrong,"writeNotPermitted");
    good(permit);refused(permit,"permissionConsumed");
    good(a.msg("permit",{{"command",command}}));refused(permit,"permissionConsumed");
    wrong=command;wrong["steps"][0]=9;refused(a.msg("permit",{{"command",wrong}}),"commandConflict");
    permit["index"]=1;good(permit);
    f.evidence["launchKey"]="boot:p2";refused(permit,"launchChanged");
    binding["operationId"]="operation2";
    refused(a.msg("bind",{{"binding",binding}}),"changedProof");
    ++peer.pid;
    f.evidence["game"]=identity(peer);
    good(a.msg("bind",{{"binding",binding}}));
    refused(permit,"writeNotPermitted");
    CHECK(good(list).dump().find("leaseId")==std::string::npos);
    f.processes=Json::array({f.host});
    refused(a.msg("release",restored),"returnNotQuiescent");
    auto offer=a.msg("offer",{{"restored",true},{"next",b.id},{"ownershipConfirmed",true}});
    wrong=offer;wrong["next"]=c.id;refused(wrong,"nonAdjacent");
    f.processes[0]["idle"]=false;
    refused(offer,"busyProcess");
    f.processes[0]["idle"]=true;f.drift=true;refused(offer,"handoffChanged");f.drift=false;
    good(offer);f.processes[0]["profile"]="Other";refused(b.msg("acquire"),"handoffChanged");
    good(a.msg("retract"));good(offer);
    CHECK(good(b.msg("acquire"))["ticket"]["incoming"]==f.processes);
    CHECK(good(a.msg("status"))["ticket"]["outcome"]=="handedOff");
    f.clock+=119*second;
    good(b.msg("heartbeat"));
    f.clock+=121*second;
    refused(b.msg("heartbeat"),"noActiveGrant");
    CHECK(good(b.msg("status"))["ticket"]["state"]=="recovery");
    refused(c.msg("acquire"),"earlierTicket");
    refused(b.msg("recover",restored),"returnNotQuiescent");
    f.processes.clear();
    good(b.msg("recover",restored));
    good(c.msg("acquire"));
    broker.reset();
    broker=std::make_unique<Scheduler>(path,f,[&]{return f.clock;});
    CHECK(good(c.msg("status"))["ticket"]["state"]=="recovery");
    refused(c.msg("release",restored),"notReturnable");
    good(c.msg("recover",restored));
    Call d;
    good(d.msg("request")); good(d.msg("cancel"));good(d.msg("cancel"));
    CHECK(good(list)["tickets"].empty());
    // The replacement is younger than the grant but cannot inherit it. A
    // fresh boot remains a different manager even with the original PID.
    Call first,next,third;
    good(first.msg("request"));good(next.msg("request"));good(third.msg("request"));
    good(first.msg("acquire"));
    f.host["identity"]["creationTimeText"]=std::to_string(++f.clock);
    f.processes=Json::array({f.host});
    good(first.msg("offer",{{"restored",true},{"next",next.id},{"ownershipConfirmed",true}}));
    good(next.msg("acquire"));
    f.processes[0]["identity"]["serverBootId"]="new-boot";
    f.stale=true;
    CHECK(good(next.msg("status"))["ticket"]["state"]=="acquired");
    f.stale=false;
    f.evidence["manager"]=f.processes[0];
    refused(next.msg("bind",{{"binding",binding}}),"managerReplaced");
    refused(next.msg("offer",{{"restored",true},{"next",third.id},{"ownershipConfirmed",true}}),"managerReplaced");
    const auto changed=good(list)["tickets"][0];
    CHECK(changed.at("state")=="recovery" && changed.at("reason")=="managerReplaced");
    CHECK(!changed.contains("managerIdentity"));
    refused(next.msg("heartbeat"),"noActiveGrant");
    refused(third.msg("acquire"),"earlierTicket");
    refused(next.msg("recover",restored),"returnNotQuiescent");
    f.processes.clear();
    good(next.msg("recover",restored));
    good(third.msg("acquire"));good(third.msg("release",restored));
    broker.reset();
    CHECK(std::filesystem::remove(path));
}
}
int main() {
    try {run();std::cout<<count<<" queue assertions passed\n";}
    catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
