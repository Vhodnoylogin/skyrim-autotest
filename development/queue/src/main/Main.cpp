#include "Client.h"
#include "WindowsHost.h"
#include <windows.h>
#include <shlobj.h>
#include <algorithm>
#include <iostream>
#include <fstream>
#include <set>

namespace {
using namespace queue;
namespace fs=std::filesystem;

Path profile() {
    PWSTR value=nullptr;
    require(SUCCEEDED(SHGetKnownFolderPath(FOLDERID_Profile,KF_FLAG_DONT_VERIFY,nullptr,&value)),"userProfile");
    Path out(value);
    CoTaskMemFree(value);
    return out;
}
Layout installed() {
    const auto server=launch::installedServer();
    require(samePath(server,launch::self().image),"installQueueFirst");
    return {profile()/L".skyrim-autotest"/L"launch-board.sqlite3",
            server.parent_path().parent_path()/L"Skyrim Launch Queue Data"};
}

std::string textIn() {
    std::string text;
    for (int c=std::cin.get();c!=EOF;c=std::cin.get()) {
        require(text.size()<launch::requestLimit,"inputLimit");
        text.push_back(static_cast<char>(c));
    }
    return text;
}
int send(const Json& reply) {
    std::cout<<reply.dump()<<'\n';
    return reply.at("ok")==true?0:2;
}
int broker(const Layout& paths,WindowsHost& source) {
    Exclusive lock(paths.runtime);
    requirePrepared(paths);
    Scheduler scheduler(paths.db(),source);
    bool quit=false;
    ULONGLONG nextSample=0;
    bool observerOk=true;
    const auto server=launch::self();
    launch::serve(launch::productionChannel(),[&](const launch::Peer& peer,std::string_view input){
        if (samePath(server.image,peer.image)) {
            try {
                auto msg=parse(input);
                if(msg.at("op")=="stop") {
                    fields(msg,{"protocol","version","op"});
                    require(msg.at("protocol")==launch::protocol && msg.at("version")==launch::version,"versionMismatch");
                    msg["op"]="list";
                    auto status=scheduler.call(peer,msg);
                    const auto& rows=status.at("processes");
                    if (status.at("ok")==true && status.at("tickets").empty() && status.at("complete")==true &&
                        std::all_of(rows.begin(),rows.end(),[](const auto& row){
                            return row.at("kind")=="steamvr" && row.value("verifiedRuntime",false);
                        })) {
                        quit=true;
                        return Json{{"ok",true},{"protocol",launch::protocol},{"version",launch::version}}.dump();
                    }
                    return Json{{"ok",false},{"error","notQuiescent"},{"protocol",launch::protocol},
                                {"version",launch::version}}.dump();
                }
            } catch (...) { /* strict dispatch below */ }
        }
        return scheduler.dispatch(peer,input);
    },[&]{
        if(!quit && GetTickCount64()>=nextSample) {
            nextSample=GetTickCount64()+2000;
            const bool ok=scheduler.recordVortex(source.observeVortex());
            if(ok!=observerOk) std::cerr<<(ok?"Vortex observation resumed\n":"Incomplete Vortex observation\n");
            observerOk=ok;
        }
        return quit;
    });
    return 0;
}

constexpr const char* help=R"(Skyrim Launch Queue 0.8.0
  version | hello | list | history [legacy|events|vortex] [before] | dashboard
  new-ticket <absolute private file>
  request | permit | bind | offer <ticket file>    payload JSON on stdin
  status | acquire | heartbeat | cancel | retract <ticket file>
  release | recover <ticket file> --restored
  rpc                                               complete JSON on stdin
  serve | stop
  check-config <targets.json>
  upgrade-native --drained | revert-native --drained   0.7 and 0.8
  migrate --drained | rollback --drained               legacy 0.6
No command starts a manager, game, deployment or VR runtime.
)";

int run(int argc,wchar_t** argv) {
    if(argc==1) return dashboard();
    const auto cmd=launch::utf8(argv[1]);
    if(cmd=="help" || cmd=="--help") {std::cout<<help;return 0;}
    if(cmd=="version") return send({{"ok",true},{"version",launch::version},{"protocol",launch::protocol}});
    if(cmd=="dashboard" && argc==2) return dashboard();
    if(cmd=="new-ticket" && argc==3) return send({{"ok",true},{"id",newTicket(argv[2])}});
    if(cmd=="check-config" && argc==3) return send({{"ok",true},{"targets",targets(parse(contents(argv[2]))).size()}});
    const bool native=cmd=="upgrade-native" || cmd=="revert-native";
    if(cmd=="serve" || cmd=="migrate" || cmd=="rollback" || native) {
        const auto paths=installed();
        WindowsHost source(targets(parse(contents(paths.runtime/"targets.json"))));
        if(cmd=="serve" && argc==2) return broker(paths,source);
        require(cmd!="serve" && argc==3 && std::wstring_view(argv[2])==L"--drained","drainRequired");
        if(native) return send(changeNative(paths,source,cmd=="revert-native"));
        return send(transition(paths,source,cmd=="rollback"));
    }
    if((cmd=="hello" || cmd=="list" || cmd=="stop") && argc==2) return send(publicCall(cmd));
    if(cmd=="history" && argc<=4) {
        const auto index=argc==4?parse(launch::utf8(argv[3])):Json(0);
        return send(local({{"op","history"},{"source",argc>=3?launch::utf8(argv[2]):"events"},{"before",index}}));
    }
    if(cmd=="rpc" && argc==2) {
        auto message=parse(textIn());
        require(message.at("protocol")==launch::protocol && message.at("version")==launch::version,"versionMismatch");
        return send(local(message));
    }
    const std::set<std::string> simple{"status","acquire","heartbeat","cancel","retract"};
    const std::set<std::string> payload{"request","permit","bind","offer"};
    if(argc<3 || (!simple.contains(cmd) && !payload.contains(cmd) && cmd!="release" && cmd!="recover"))
        throw Refusal("unknownCommand");
    auto message=ticketCredentials(argv[2]);
    message["op"]=cmd;
    if(cmd=="release" || cmd=="recover") {
        require(argc==4 && std::wstring_view(argv[3])==L"--restored","restorationRequired");
        message["restored"]=true;
    } else {
        require(argc==3,"unexpectedParameter");
        if(payload.contains(cmd)) {
            auto input=parse(textIn());
            if(cmd=="offer") {
                fields(input,{"next","restored","ownershipConfirmed"});
                message.update(input);
            } else message[cmd=="request"?"spec":cmd=="bind"?"binding":"command"]=std::move(input);
        }
    }
    return send(local(std::move(message)));
}
}

int wmain(int argc,wchar_t** argv) {
    try {return run(argc,argv);}
    catch(const Refusal& e) {return send({{"ok",false},{"error",e.what()}});}
    catch(const Json::exception&) {return send({{"ok",false},{"error","invalidInput"}});}
    catch(...) {return send({{"ok",false},{"error","queueUnavailable"}});}
}
