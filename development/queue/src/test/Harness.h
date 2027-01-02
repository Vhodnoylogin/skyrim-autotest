#pragma once
#include "Admission.h"
#include "Resources.h"
#include <iostream>
#include <map>

namespace sample {
using namespace queue;
inline unsigned count=0;
inline void check(bool ok,int line) {
    if(!ok) throw std::runtime_error("assertion "+std::to_string(line));
    ++count;
}
#define CHECK(x) ::sample::check((x),__LINE__)

inline Json request(std::string op) {
    return {{"version",launch::version},{"protocol",launch::protocol},{"op",op}};
}
struct Test {
    std::string id=launch::randomId(),owner=launch::randomId()+launch::randomId();
    std::string target="flat",edition="se",mode="flat",access="background";
    bool handoff=false;
    launch::Peer manager{1234,"0",L"D:\\Sample\\Manager.exe"};
    launch::Peer player{4100,"0",L"D:\\Game\\Game.exe"};
    std::string boot=launch::randomId(),instance=launch::randomId(),op=launch::randomId();
    std::string lease=launch::randomId(),resource=launch::randomId()+launch::randomId();
    std::string profile="Autotest-Пример",launchKey="boot:1",launchId=launch::randomId();
    Tick loaderBirth=0;
    Json credentials() const {return {{"ownerKey",owner},{"id",id}};}
    Json spec() const {
        return {{"requester","Тест"},{"edition",edition},{"mode",mode},{"target",target},{"handoff",handoff},{"access",access}};
    }
    Json delegation() const {
        return {{"pid",manager.pid},{"creationTimeText",manager.birth},{"operationId",op},
                {"serverBootId",boot},{"instanceId",instance}};
    }
    Json binding() const {
        return {{"serverBootId",boot},{"instanceId",instance},{"leaseId",lease},{"profile",profile},
                {"operationId",launchId},{"run","run"}};
    }
    Json msg(const std::string& action,Json overrides=Json::object()) const {
        auto m=request(action);m.update(credentials());
        if(action=="request") m["spec"]=spec();
        if(action=="release" || action=="recover") m["restored"]=true;
        if(action=="delegate" || action=="reconcile") m["delegation"]=delegation();
        if(action=="bind") m["binding"]=binding();
        m.update(overrides);
        return m;
    }
    Json bridge(const std::string& action,Json overrides=Json::object()) const {
        auto m=request("bridge"+action);
        m.update({{"id",id},{"operationId",op},{"serverBootId",boot},{"instanceId",instance},{"resourceId",resource}});
        if(action=="Ready") m.update({{"leaseId",lease},{"profile",profile}});
        if(action=="Game") m.update({{"binding",binding()},{"launchKey",launchKey},{"game",identity(player)},
                                    {"loaderPid",7820},{"loaderBirth",std::to_string(loaderBirth)}});
        if(action=="Exited") m["launchKey"]=launchKey;
        if(action=="Finish") m["outcome"]="restored";
        m.update(overrides);
        return m;
    }
};
struct Harness {
    Tick clock=134001234567891230;
    Targets registry{{"flat","se","mo2","base-se",L"D:\\Sample\\Manager.exe"},
                     {"vr","vr","mo2","base-vr",L"D:\\Other\\Manager.exe"},
                     {"alias","vr","vortex","base-se",L"D:\\Test\\Vortex.exe"},
                     {"electron","se","vortex","base-se",L"D:\\Test\\Vortex.exe"},
                     {"shared","vr","vortex","other",L"D:\\Test\\Vortex.exe"}};
    std::map<unsigned,launch::Peer> peers;
    std::filesystem::path path=std::filesystem::current_path()/("test-admin-"+launch::randomId()+".sqlite3");
    std::unique_ptr<Scheduler> broker;
    launch::Peer user=launch::self();
    Harness(){restart();}
    ~Harness(){broker.reset();std::error_code ec;std::filesystem::remove(path,ec);}
    void restart() {
        broker.reset();
        broker=std::make_unique<Scheduler>(path,registry,[&]{return clock;},
            [&](std::uint32_t pid){return peers.at(pid);});
    }
    Json call(const launch::Peer& peer,const Json& message,const char* error=nullptr) {
        const auto raw=broker->dispatch(peer,message.dump());
        Json r=parse(raw);
        CHECK(r.at("protocol")==launch::protocol && r.at("version")==launch::version);
        if(message.contains("ownerKey")) CHECK(raw.find(field(message,"ownerKey"))==std::string::npos);
        if((error && (r.at("ok")!=false || r.at("error")!=error)) || (!error && r.at("ok")!=true))
            throw std::runtime_error(field(message,"op")+" expected "+(error?error:"ok")+", got "+raw);
        ++count;
        return r;
    }
    Json command(const Json& message,const char* code=nullptr){return call(user,message,code);}
    Json own(const Test& t,const std::string& action,const char* error=nullptr,Json overrides=Json::object()) {
        return command(t.msg(action,overrides),error);
    }
    Json signal(const Test& t,const std::string& action,const char* error=nullptr,Json more=Json::object()) {
        auto r=call(t.manager,t.bridge(action,more),error);
        if(error) return r;
        const auto& a=r.at("admission");
        CHECK(a.at("schema")==admissionSchema && a.at("id")==t.id && a.at("target")==t.target &&
              a.at("operationId")==t.op && a.at("serverBootId")==t.boot && a.at("instanceId")==t.instance &&
              a.at("edition")==t.edition && a.at("mode")==t.mode && a.at("access")==t.access);
        CHECK(!a.contains("ownerKey") && !a.contains("game") && !a.contains("pid"));
        CHECK(a.at("canLaunch")== (a.at("phase")=="ready" && a.at("state")=="acquired"));
        CHECK(a.at("canChange")== ((a.at("phase")=="ready" || a.at("phase")=="claimed") && a.at("state")=="acquired"));
        return a;
    }
    void acquire(const Test& t) {
        own(t,"request");
        CHECK(own(t,"acquire")["ticket"]["state"]=="acquired");
    }
    void start(Test& t) {
        t.manager.birth=std::to_string(++clock);
        peers[t.manager.pid]=t.manager;
        own(t,"delegate");
    }
    void game(Test& t) {
        t.loaderBirth=++clock;
        t.player.birth=std::to_string(++clock);
        t.launchId=launch::randomId();
        t.launchKey=launch::randomId();
    }
    void claimed(Test& t) {
        acquire(t);
        start(t);
        CHECK(signal(t,"Claim").at("phase")=="claimed");
    }
    void ready(Test& t) {
        claimed(t);
        signal(t,"Ready");
        game(t);
    }
    void running(Test& t) {
        ready(t);
        signal(t,"Game");
        own(t,"bind");
    }
};
inline Test vr() {
    Test b;
    b.target="vr";b.mode="virtual";b.edition="vr";b.access="interactive";
    b.manager={5432,"0",L"D:\\Other\\Manager.exe"};b.player.pid=4200;
    return b;
}
} // namespace sample
