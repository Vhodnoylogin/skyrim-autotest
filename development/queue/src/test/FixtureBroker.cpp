// Private test endpoint only. No production name, target, database, or grant.
#include "Resources.h"
#include <chrono>
#include <iostream>
#include <iterator>

namespace {
using namespace queue;
namespace fs=std::filesystem;
using namespace std::chrono_literals;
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
        Scheduler scheduler(fs::current_path()/"fixture.sqlite3",targets(parse(contents("targets.json"))));
        bool closed=false,ready=false;
        const auto end=std::chrono::steady_clock::now()+600s;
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
