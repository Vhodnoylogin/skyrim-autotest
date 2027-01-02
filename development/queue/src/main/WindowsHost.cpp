#include "WindowsHost.h"
#include "Resources.h"
#include <windows.h>
#include <tlhelp32.h>
#include <algorithm>
#include <cwctype>
#include <map>
#include <set>
#include <fstream>

namespace queue {
namespace {
namespace fs=std::filesystem;

struct Snapshot {
    HANDLE handle;
    explicit Snapshot(DWORD flags,DWORD pid=0):handle(CreateToolhelp32Snapshot(flags,pid)) {
        require(handle!=INVALID_HANDLE_VALUE,"hostUnavailable");
    }
    Snapshot(const Snapshot&)=delete;
    ~Snapshot(){CloseHandle(handle);}
};

std::wstring lower(std::wstring s) {
    for (auto& c:s) c=static_cast<wchar_t>(std::towlower(c));
    return s;
}

const std::map<std::wstring,std::wstring> steam{
    {L"vrserver.exe",L"bin/win64/vrserver.exe"},{L"vrmonitor.exe",L"bin/win64/vrmonitor.exe"},
    {L"vrcompositor.exe",L"bin/win64/vrcompositor.exe"},{L"vrstartup.exe",L"bin/win64/vrstartup.exe"},
    {L"vrdashboard.exe",L"bin/win64/vrdashboard.exe"},{L"vrprismhost.exe",L"bin/win64/vrprismhost.exe"},
    {L"vrwebhelper.exe",L"bin/vrwebhelper/win64/vrwebhelper.exe"},
    {L"steamvr_room_setup.exe",L"tools/steamvr_room_setup/win64/steamvr_room_setup.exe"}};
const std::map<std::wstring,std::string> known{
    {L"modorganizer.exe","mo2"},{L"vortex.exe","vortex"},{L"bridgeprobe.exe","probe"},
    {L"skyrimse.exe","game"},{L"skyrimvr.exe","game"},
    {L"skse64_loader.exe","loader"},{L"sksevr_loader.exe","loader"}};

std::map<DWORD,std::wstring> enumerate(std::map<DWORD,DWORD>* parents=nullptr) {
    Snapshot snapshot(TH32CS_SNAPPROCESS);
    PROCESSENTRY32W entry{};entry.dwSize=sizeof(entry);
    require(Process32FirstW(snapshot.handle,&entry)!=0,"hostUnavailable");
    bool system=false;
    std::map<DWORD,std::wstring> processes;
    do {
        system|=entry.th32ProcessID==4;
        auto name=lower(entry.szExeFile);
        if(parents && name==L"vortex.exe") parents->emplace(entry.th32ProcessID,entry.th32ParentProcessID);
        if(steam.contains(name) || known.contains(name)) processes.emplace(entry.th32ProcessID,std::move(name));
    } while(Process32NextW(snapshot.handle,&entry));
    require(GetLastError()==ERROR_NO_MORE_FILES && system,"incompleteProcessView");
    return processes;
}

std::set<std::string> drivers(DWORD pid) {
    Snapshot snapshot(TH32CS_SNAPMODULE,pid);
    MODULEENTRY32W entry{};entry.dwSize=sizeof(entry);
    std::set<std::string> result;
    require(Module32FirstW(snapshot.handle,&entry)!=0,"steamVrUnavailable");
    do {
        auto name=lower(entry.szModule);
        if(name.starts_with(L"driver_") && name.ends_with(L".dll"))
            result.insert(launch::utf8(lower(entry.szExePath)));
    } while(Module32NextW(snapshot.handle,&entry));
    require(GetLastError()==ERROR_NO_MORE_FILES && !result.empty(),"steamVrUnverified");
    return result;
}

fs::path absolute(const Json& j,std::string_view name) {
    fs::path p=launch::wide(field(j,name,2048));
    p.make_preferred();
    const auto& nameText=p.native();
    require(p.is_absolute() && p.root_name().native().size()==2 && p.lexically_normal().native()==nameText &&
            nameText.find(L':',2)==std::wstring::npos,
            "absoluteLocalPathRequired");
    return p;
}

void classifySteam(Json& rows,const std::vector<Target>& allowed) {
    std::vector<Json*> active;
    const Target* adapter=nullptr;
    std::set<std::wstring> required{L"vrmonitor.exe",L"vrserver.exe",L"vrcompositor.exe"};
    DWORD server=0;
    for(auto& row:rows) {
        if(row.at("kind")=="mo2") {
            if(!row.contains("target") || adapter) return;
            for(auto& t:allowed) if(t.id==field(row,"target")) adapter=&t;
        } else if(row.at("kind")=="steamvr") active.push_back(&row);
        else return;
    }
    // SteamVR alone is not evidence of ownership. Require the exact handed-off
    // manager as well as the registered runtime, roles and driver set.
    if(active.empty() || !adapter || adapter->edition!="vr" || adapter->steamVr.empty()) return;
    for(auto* row:active) {
        const auto& id=row->at("identity");
        fs::path path=launch::wide(field(id,"path",32767));
        auto name=lower(path.filename().native());
        if(!steam.contains(name) || name==L"vrstartup.exe" || name==L"steamvr_room_setup.exe" ||
           !samePath(path,adapter->steamVr/steam.at(name))) return;
        if(name==L"vrmonitor.exe" || name==L"vrserver.exe" || name==L"vrcompositor.exe")
            if (!required.erase(name)) return;
        if(name==L"vrserver.exe") server=number(id,"pid");
    }
    if(!required.empty()) return;
    const auto files=drivers(server);
    bool virtualDriver=false;
    for (const auto& file:files) {
        fs::path path=launch::wide(file);
        if(path.filename()==L"driver_null.dll") {
            if(virtualDriver || !samePath(path,adapter->steamVr/"drivers/null/bin/win64/driver_null.dll")) return;
            virtualDriver=true;
        }
    }
    Json fingerprint=files;
    for(auto* row:active) {
        row->update({{"mode",virtualDriver?"virtual":"hardware"},{"target",adapter->id},{"idle",true}});
        row->at("identity")["drivers"]=launch::sha256(fingerprint.dump());
        row->erase("reason");
    }
}
} // namespace

std::string contents(const std::filesystem::path& path) {
    std::ifstream stream(path,std::ios::binary|std::ios::ate);
    const auto size=stream.tellg();
    require(size>0 && size<=1024*1024,"configUnavailable");
    std::string data(static_cast<std::size_t>(size),'\0');
    stream.seekg(0);
    require(stream.read(data.data(),size).good() && stream.peek()==EOF,"configChanged");
    return data;
}

std::vector<Target> targets(const Json& config) {
    fields(config,{"schema","targets"});
    const auto& rows=config.at("targets");
    require(config.at("schema")=="launch-targets/1" && rows.is_array() && !rows.empty() && rows.size()<=32,
            "invalidConfiguration");
    std::vector<Target> result;
    for(const auto& row:rows) {
        Target t;
        t.provider=field(row,"provider");
        t.id=field(row,"id",64);t.edition=field(row,"edition");
        require(t.edition=="se" || t.edition=="vr","wrongEdition");
        t.game=absolute(row,"game");
        t.manager=absolute(row,"manager");
        require(lower(t.game.filename().native())==(t.edition=="se"?L"skyrimse.exe":L"skyrimvr.exe"),"wrongImage");
        if(t.provider=="mo2") {
            if (row.contains("storage")) {
                fields(row,{"id","edition","provider","manager","game","port","wanted","steamVR","storage"});
                const auto& storage=row.at("storage");
                fields(storage,{"profiles","mods","overwrite","documents","saves"});
                for (auto name:{"profiles","mods","overwrite","documents","saves"})
                    t.storage[name]=absolute(storage,name);
            } else fields(row,{"id","edition","provider","manager","game","port","wanted","steamVR"});
            require(lower(t.manager.filename().native())==L"modorganizer.exe","wrongManager");
            t.port=number(row,"port");t.wanted=number(row,"wanted");
            require(t.port<=65535 && t.wanted<=65535,"invalidPort");
            if(!row.at("steamVR").is_null()) {
                require(t.edition=="vr","wrongEdition");
                t.steamVr=absolute(row,"steamVR");
            }
        } else {
            fields(row,{"id","edition","provider","manager","game"});
            require(t.provider=="vortex" && lower(t.manager.filename().native())==L"vortex.exe","unknownProvider");
        }
        for(const auto& previous:result)
            require(previous.id!=t.id && !(t.provider=="mo2" && samePath(t.manager,previous.manager)),"ambiguousTarget");
        result.push_back(std::move(t));
    }
    return result;
}

bool registeredRuntime(const std::vector<Target>& allowed,const fs::path& image) {
    const auto it=steam.find(lower(image.filename().native()));
    if (it==steam.end()) return false;
    return std::any_of(allowed.begin(),allowed.end(),[&](const auto& t) {
        return t.edition=="vr" && !t.steamVr.empty() && samePath(image,t.steamVr/it->second);
    });
}
void verifyFocus(const Json& spec,const Json& rows,const Json& pair,unsigned foreground) {
    if (resources::background(spec) && std::any_of(rows.begin(),rows.end(),
            [](const Json& row){return row.at("kind")=="steamvr";})) {
        require(foreground && foreground!=number(pair.at("manager"),"pid") &&
                foreground!=number(pair.at("game"),"pid"),"foregroundInput");
    }
}
const Target& WindowsHost::select(const Json& spec) const {
    const auto id=field(spec,"target");
    for(auto& t:targets_) if(t.id==id && t.edition==field(spec,"edition")) return t;
    throw Refusal("unknownTarget");
}
void WindowsHost::validateTarget(const Json& spec) {
    const auto& t=select(spec);
    require(fs::is_regular_file(t.manager) && fs::is_regular_file(t.game),"missingInstallation");
    require(t.provider=="mo2","vortexBridgeUnavailable");
}
Json WindowsHost::resources(const Json& spec) {
    return physicalResources(select(spec));
}
void annotateVortex(Json& rows,const std::vector<Target>& targets) {
    for (auto& row:rows) {
        if(row.at("kind")!="vortex" || !row.contains("identity")) continue;
        const auto& id=row.at("identity");
        const auto image=launch::wide(field(id,"path",32767));
        // Matching a binary is not evidence of the selected game or profile.
        auto& matches=row["registeredTargets"]=Json::array();
        for (const auto& t:targets)
            if(t.provider=="vortex" && samePath(t.manager,image)) matches.push_back(t.id);
        row["processRole"]="rootCandidate";
        for(const auto& parent:rows) {
            if(parent.at("kind")!="vortex" || row.at("parentPid")!=parent.at("pid")) continue;
            row["processRole"]="unresolved";
            if(parent.contains("identity")) {
                const auto& owner=parent.at("identity");
                if(decimal(owner,"creationTimeText")<decimal(id,"creationTimeText") &&
                   samePath(launch::wide(field(owner,"path",32767)),image)) {
                    row["processRole"]="child";
                    row["parentCreationTimeText"]=owner.at("creationTimeText");
                }
            }
            break;
        }
    }
}

// Lightweight observation for the broker's idle tick. Never contact a manager,
// inspect arguments, or treat a remembered process as launch authority.
Observation WindowsHost::observeVortex() const {
    Observation result{false,now()};
    try {
        std::map<DWORD,DWORD> parents;
        enumerate(&parents);
        for(const auto& [pid,parent]:parents) {
            const auto p=launch::identity(pid);
            require(lower(p.image.filename().native())==L"vortex.exe","processChanged");
            result.rows.push_back({{"kind","vortex"},{"pid",pid},{"parentPid",parent},{"identity",identity(p)}});
        }
        if(!parents.empty()) {
            std::map<DWORD,DWORD> after;
            enumerate(&after);
            if(parents!=after) return result;
            for(const auto& row:result.rows)
                if(identity(launch::identity(number(row,"pid")))!=row.at("identity")) return result;
        }
        annotateVortex(result.rows,targets_);
        result.complete=true;
    } catch(...) {result.complete=false;}
    return result;
}

Observation WindowsHost::scan() {return inventory(true);}
Observation WindowsHost::inventory(bool detailed,const std::string& own) {
    Observation result{false,now()};
    try {
        std::map<DWORD,DWORD> parents;
        const auto inventory=enumerate(&parents);
        for(const auto& [pid,name]:inventory) {
            const auto kind=steam.contains(name)?std::string("steamvr"):known.at(name);
            Json row{{"kind",kind},{"pid",pid},{"idle",false},{"reason","unverifiedProcess"}};
            try {
                const auto p=launch::identity(pid);
                require(lower(p.image.filename().native())==name,"processChanged");
                row["identity"]=identity(p);
                if (kind=="steamvr") {
                    if (registeredRuntime(targets_,p.image)) {
                        row["verifiedRuntime"]=true;
                        row["reason"]="steamVrInUse";
                    }
                } else if (kind=="vortex") {
                    row["parentPid"]=parents.at(pid);
                    row["reason"]="vortexBridgeUnavailable";
                }
                else if (kind=="mo2") {
                    for(const auto& t:targets_) if(t.provider=="mo2" && samePath(t.manager,p.image)) {
                        if (detailed || own!=t.id) row=Bridge(t,p).status();
                        else row["target"]=t.id;
                        if (!t.storage.empty()) {
                            result.resources[t.id]=physicalResources(t);
                            row["resourceTarget"]=t.id;
                        }
                        break;
                    }
                } else if(kind=="game" || kind=="loader") row["reason"]="activeGameOrLoader";
            } catch (const Refusal& e) {row["reason"]=e.what();}
            catch (...) {row["reason"]="unavailable";}
            result.rows.push_back(std::move(row));
        }
        // Only a verified running manager can associate a second game with
        // its storage. An arbitrary program name proves no such association.
        for (auto& row:result.rows) {
            if (!row.contains("identity") || (row.at("kind")!="game" && row.at("kind")!="loader")) continue;
            const fs::path image=launch::wide(field(row.at("identity"),"path",32767));
            for (const auto& t:targets_) if (result.resources.contains(t.id)) {
                const auto loader=t.game.parent_path()/(t.edition=="se"?L"skse64_loader.exe":L"sksevr_loader.exe");
                if (samePath(t.game,image) || samePath(loader,image)) {
                    if(row.contains("resourceTarget")) {row.erase("resourceTarget");break;}
                    row["resourceTarget"]=t.id;
                }
            }
        }
        annotateVortex(result.rows,targets_);
        if (detailed) classifySteam(result.rows,targets_);
        result.complete=inventory==enumerate();
    } catch (...) {result.complete=false;}
    return result;
}

Json WindowsHost::proof(const Json& spec,const Json& binding) {
    return prove(Json{{"spec",spec},{"id","standalone"},{"resources",resources(spec)}},binding,{});
}
Json WindowsHost::prove(const Json& ticket,const Json& binding,const std::vector<Json>& pending) {
    const auto& spec=ticket.at("spec");
    const auto& t=select(spec);
    require(t.provider=="mo2","unsupportedManager");
    auto capture=[&] {
        const auto snapshot=inventory(false,t.id);
        require(snapshot.fresh(now()),"processesChanged");
        const auto rows=resources::relevant(ticket,snapshot,pending);
        Json pair=Json::object();
        for(const auto& row:rows) {
            if (row.at("kind")=="mo2") {
                require(!pair.contains("manager"),"extraManager");
                require(row.value("target","")==t.id,"invalidManager");
                pair["manager"]=row.at("identity");
            } else if (row.at("kind")=="game") {
                require(!pair.contains("game"),"extraGame");
                require(samePath(launch::wide(field(row.at("identity"),"path",32767)),t.game),"gameChanged");
                pair["game"]=row.at("identity");
            } else if (row.at("kind")=="loader") throw Refusal("waitForLoaderExit");
            else {
                require(t.edition=="vr" && row.at("kind")=="steamvr" &&
                        row.value("verifiedRuntime",false),"unrelatedProcess");
                const auto name=lower(fs::path(launch::wide(field(row.at("identity"),"path",32767))).filename().native());
                require(name!=L"vrstartup.exe" && name!=L"steamvr_room_setup.exe","unrelatedProcess");
                pair["runtime"].push_back(row.at("identity"));
            }
        }
        require(pair.contains("manager") && pair.contains("game"),"missingProcess");
        if (resources::background(spec)) {
            DWORD foreground=0;
            GetWindowThreadProcessId(GetForegroundWindow(),&foreground);
            verifyFocus(spec,snapshot.rows,pair,foreground);
        }
        return pair;
    };
    const auto before=capture();
    auto proof=Bridge(t,launch::identity(number(before.at("manager"),"pid"))).proof(binding);
    require(proof.at("game")==before.at("game") && before==capture(),"processesChanged");
    return proof;
}
} // namespace queue
