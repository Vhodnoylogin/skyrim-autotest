// Test-only executable run as a descendant of the native Bridge test loader.
// It has no route to the production broker and never touches a game.
#include <autotest/Execution.h>
#include "QueueAuthority.h"
#include "DevBenchEndpoint.h"
#include <iostream>
#include <iterator>
#include <cstdlib>

namespace {
using namespace autotest;
using namespace std::chrono_literals;
std::wstring setting(const wchar_t* name) {
    wchar_t value[2048]{};
    size_t size=0;
    if(_wgetenv_s(&size,value,name)!=0 || size<=1) throw std::runtime_error("fixtureEnvironment");
    return value;
}
struct PaperGame final : Game {
    Epoch current{launch::randomId(),1};
    int items=0;
    Epoch epoch() const override {return current;}
    Json identity() const override {return {{"game","Paper garden"}};}
    std::string unavailable(Action id) const override {
        return id==Action::scene || id==Action::count || id==Action::add ? "" : "unsupported";
    }
    void check(Action,const Json& args) const override {
        if(args.contains("item") && args.at("item")!="apple") throw std::invalid_argument("wrongFruit");
    }
    Sample perform(Action a,Json args,Epoch expected,Deadline end) override {
        if (expected!=current || Clock::now()>=end) return Sample::failed("sessionChanged");
        if(a==Action::add) items+=args.at("quantity").get<int>();
        Json value{{"ready",true},{"count",items}};
        if(a==Action::add) value.update({{"before",items-args.at("quantity").get<int>()},{"added",args.at("quantity")}});
        return {value,Json{{"unit","apple"}}};
    }
};
std::string dial(std::string_view data,Deadline deadline) {
    auto endpoint=setting(L"AUTOTEST_TEST_QUEUE");
    if(!endpoint.starts_with(L"Queue.Test.")) throw std::runtime_error("fixtureRequired");
    return launch::exchange(endpoint,setting(L"AUTOTEST_TEST_BROKER"),data,deadline);
}
}
int wmain(int argc,wchar_t** argv) {
    try {
        const auto endpoint=setting(L"AUTOTEST_TEST_GAME");
        if(!endpoint.starts_with(L"Game.Test.")) return 1;
        if(argc==3 && std::wstring_view(argv[1])==L"--call") {
            std::string message{std::istreambuf_iterator<char>(std::cin),{}};
            std::cout<<launch::exchange(endpoint,argv[2],message,Clock::now()+15s)<<std::endl;
            return 0;
        }
        if(argc!=2 || std::wstring_view(argv[1])!=L"--descendant") return 2;
        PaperGame game;
        adapters::QueueAuthority owner(dial);
        Execution execution(game,owner);
        bool stop=false;
        const auto end=Clock::now()+40s;
        launch::serve(endpoint,[&](const launch::Peer&,std::string_view message){
            if(message=="end-test") {stop=true;return std::string("{}");}
            if(message.find('\0')!=message.npos) return std::string(R"({"ok":false,"error":"embeddedNul"})");
            std::string result;
            const std::string body(message);
            adapters::DevBenchEndpoint::receive(&execution,body.c_str(),&result,[](void* sink,const char* bytes){
                static_cast<std::string*>(sink)->assign(bytes);
            });
            return result;
        },[&]{return stop || Clock::now()>=end;});
        return 28;
    } catch(const std::exception& e) {std::cerr<<e.what()<<'\n';return 1;}
}
