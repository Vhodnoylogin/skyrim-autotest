// Private test endpoint only. No production name, target, database, or grant.
#include "WindowsHost.h"
#include <chrono>
#include <iostream>
#include <iterator>

namespace {
using namespace queue;
namespace fs=std::filesystem;
using namespace std::chrono_literals;
struct Observer final : Provider {
    const fs::path root=fs::current_path();
    void validateTarget(const Json& spec) override {
        require(spec.at("target")=="test-only","fixtureOnly");
    }
    std::pair<Target,launch::Peer> data() {
        auto record=parse(contents(root/"manager.json"));
        auto peer=launch::identity(number(record,"pid"));
        require(samePath(peer.image,root/"environment_server.exe"),"fixtureManager");
        auto game=fs::path(launch::wide(field(record,"game",2048)));
        require(game.filename()=="bridge-probe.exe" && game.parent_path().filename()=="game" &&
                samePath(game.parent_path().parent_path().parent_path().parent_path(),root),"fixtureGame");
        auto port=number(record,"port");
        Target target{"test-only",field(record,"edition"),"mo2",peer.image,game,{},port,port};
        return {target,peer};
    }
    Observation scan() override {
        Observation result{true,now()};
        // Only the private fixture has a synthetic inventory. No real VR processes.
        if (fs::exists(root/"fixture-steam"))
            result.rows.push_back({{"kind","steamvr"},{"pid",8888},{"verifiedRuntime",true},{"idle",false}});
        if(fs::exists(root/"manager.json")) {
            auto [t,p]=data();
            result.rows.push_back(Bridge(t,p).status());
        }
        return result;
    }
    Json proof(const Json& spec,const Json& binding) override {
        validateTarget(spec);
        auto [t,p]=data();
        require(spec.at("edition")==t.edition,"fixtureEdition");
        return Bridge(t,p).proof(binding);
    }
};
}
int wmain(int argc,wchar_t** argv) {
    try {
        require(argc==3,"fixtureArguments");
        std::wstring op=argv[1], endpoint=argv[2];
        require(endpoint.starts_with(L"Queue.Test."),"fixtureOnly");
        if(op==L"call") {
            std::string message{std::istreambuf_iterator<char>(std::cin),{}};
            std::cout<<launch::exchange(endpoint,launch::self().image,message,
                       std::chrono::steady_clock::now()+15s)<<std::endl;
            return 0;
        }
        require(op==L"serve","fixtureMode");
        Observer source;
        Scheduler scheduler(fs::current_path()/"fixture.sqlite3",source);
        bool closed=false,ready=false;
        const auto end=std::chrono::steady_clock::now()+180s;
        launch::serve(endpoint,[&](const launch::Peer& client,std::string_view request){
            if(request=="end-test" && client.image==launch::self().image) {
                closed=true;return std::string("{}");
            }
            return scheduler.dispatch(client,request);
        },[&]{
            if(!ready) {std::cout<<"ready"<<std::endl;ready=true;}
            return closed || std::chrono::steady_clock::now()>=end;
        });
        return closed?0:2;
    } catch(const std::exception& e) {std::cerr<<e.what()<<std::endl;return 1;}
}
