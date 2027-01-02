#include <LocalChannel.h>
#include <atomic>
#include <chrono>
#include <iostream>
#include <thread>
#include <stdexcept>
#include <windows.h>

using namespace std::chrono_literals;
namespace {
using Clock=std::chrono::steady_clock;
void check(bool ok,const char* why) {if(!ok) throw std::runtime_error(why);}
template<class Op>
void refused(Op op) {
    try {op();} catch(std::runtime_error&) {return;}
    throw std::runtime_error("unexpectedly accepted");
}
void run() {
    const auto path=L"Queue.Test."+launch::wide(launch::randomId());
    const auto peer=launch::self();
    check(launch::sha256("abc")=="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","SHA-256");
    check(!peer.birth.empty() && peer.pid==GetCurrentProcessId(),"process identity");
    check(launch::utf8(launch::wide("Тест и ёж"))=="Тест и ёж","utf");
    check(path!=launch::productionChannel(),"fixture isolation");
    std::atomic<bool> ready=false;
    std::atomic<int> count=0;
    std::string failure;
    std::jthread server([&](std::stop_token stop){
        try {
            launch::serve(path,[&](const launch::Peer& client,std::string_view text) {
                check(client==peer,"identity");
                ++count;
                if(text=="lost") std::this_thread::sleep_for(120ms);
                return std::string(text);
            },[&]{ready=true; return stop.stop_requested();});
        } catch (const std::exception& e) {failure=e.what(); ready=true;}
    });
    while(!ready) std::this_thread::yield();
    check(failure.empty(),"server startup");
    auto call=[&](std::string data){
        check(launch::exchange(path,peer.image,data,Clock::now()+1500ms)==data,"message roundtrip");
    };
    call("Hello");
    refused([&]{launch::serve(path,{},[]{return true;});});
    refused([&]{launch::exchange(path,peer.image.parent_path()/"Unknown.exe","x",Clock::now()+1s);});
    refused([&]{call(std::string(launch::requestLimit+1,'x'));});
    refused([&]{launch::exchange(path,peer.image,"lost",Clock::now()+50ms);});
    call(std::string(launch::requestLimit,'!'));
    for (int i=0;i<15;++i) call("Профиль с пробелами");
    check(count==18,"unexpected request count");
    server.request_stop();
    server.join();
    check(failure.empty(),"server stopped unexpectedly");
}
}
int main() {
    try { run(); std::cout<<"Local IPC and process checks passed\n"; }
    catch(const std::exception& e) {std::cerr<<e.what()<<"\n";return 1;}
}
