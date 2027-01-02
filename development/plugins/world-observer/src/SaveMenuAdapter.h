#pragma once
#include "WorldRuntime.h"
#include "MainMenuAdapter.h"
#include "autotest/Game.h"
#include <filesystem>
#include <algorithm>

namespace observer::world::save_menu {
using namespace autotest;
namespace fs=std::filesystem;
struct Save {
    std::string name;
    fs::file_time_type modified;
    std::uintmax_t bytes;
};

// Resolve only the save folder exposed to the game. No caller-supplied path,
// no profile or mod-manager APIs and no file writes.
inline Sample list(std::vector<Save>& saves, Deadline end) {
    const auto base=SKSE::log::log_directory();
    auto* ini=RE::INISettingCollection::GetSingleton();
    const auto* local=ini?ini->GetSetting("sLocalSavePath:General"):nullptr;
    if (!base || !local || !local->GetString() || !*local->GetString())
        return Sample::failed("saveDirectoryUnavailable");
    fs::path sub(local->GetString());
    if (sub.has_root_path()) return Sample::failed("unsupportedSaveDirectory");
    for (const auto& part:sub) if (part==".." || part=="." || part.native().find(L':')!=std::wstring::npos)
        return Sample::failed("unsupportedSaveDirectory");
    auto directory=base->parent_path()/sub;
    std::error_code ec;
    fs::directory_iterator it(directory,ec), stop;
    if (ec) return Sample::failed("saveDirectoryUnavailable");
    for (;it!=stop;it.increment(ec)) {
        if (ec || Clock::now()>=end) return Sample::failed("incompleteSaveListing");
        const auto& f=*it;
        if (_wcsicmp(f.path().extension().c_str(),L".ess")!=0) continue;
        if (!f.is_regular_file(ec) || ec || f.is_symlink(ec) || ec) return Sample::failed("invalidSaveEntry");
        const auto bytes=f.file_size(ec);
        if (ec || !bytes) return Sample::failed("saveNotReady");
        auto when=f.last_write_time(ec);
        if (ec || saves.size()>=4096) return Sample::failed("incompleteSaveListing");
        auto name=f.path().stem().u8string();
        if (name.empty() || name.size()>255) return Sample::failed("unsupportedSaveName");
        saves.push_back({std::string(name.begin(),name.end()),when,bytes});
    }
    if (ec) return Sample::failed("incompleteSaveListing");
    std::sort(saves.begin(),saves.end(),[](const Save& a,const Save& b){
        return a.modified!=b.modified?a.modified>b.modified:a.name<b.name;
    });
    json rows=json::array();
    for (const auto& s:saves) {
        if (rows.size()==256) break;
        rows.push_back({{"name",s.name},{"bytes",std::to_string(s.bytes)},
                        {"modified",std::to_string(s.modified.time_since_epoch().count())}});
    }
    return {json{{"saves",std::move(rows)},{"total",saves.size()},{"truncated",saves.size()>256},
        {"latestAmbiguous",saves.size()>1 && saves[0].modified==saves[1].modified}},nullptr};
}

// SKSE schedules save transitions at its own event point. Checking the
// registered signature first also handles a missing or partial script install.
inline Sample dispatch(const std::string* stem,const Epoch& epoch,Deadline end) {
    using namespace RE::BSScript;
    auto* vm=Internal::VirtualMachine::GetSingleton();
    RE::BSTSmartPointer<ObjectTypeInfo> type;
    const RE::BSFixedString script("Game"),function(stem?"LoadGame":"QuitToMainMenu");
    if (!vm || !vm->GetScriptObjectType(script,type) || !type) return Sample::failed("gameScriptUnavailable");
    auto* global=type->GetGlobalFuncIter();
    const IFunction* match=nullptr;
    for (std::uint32_t i=0;global && i<type->GetNumGlobalFuncs();++i) {
        auto* f=global[i].func.get();
        if (f && f->GetName()==function) { match=f; break; }
    }
    if (!match || match->GetParamCount()!=(stem?1u:0u)) return Sample::failed("gameFunctionUnavailable");
    if (stem) {
        RE::BSFixedString name;
        TypeInfo parameter;
        match->GetParam(0,name,parameter);
        if (!parameter.IsString()) return Sample::failed("unsupportedLoadSignature");
    }
    if (epoch.generation!=generation.load() || Clock::now()>=end)
        return Sample::failed("writePreconditionChanged");
    RE::BSTSmartPointer<IStackCallbackFunctor> callback;
    auto* args=stem?RE::MakeFunctionArguments(RE::BSFixedString(stem->c_str())):RE::MakeFunctionArguments();
    if (!vm->DispatchStaticCall(script,function,args,callback)) return Sample::failed("gameDispatchRejected",true);
    json result={{"dispatched",true},{"function",function.c_str()}};
    if (stem) result["name"]=*stem;
    return {std::move(result),nullptr};
}

inline Sample execute(Action action,const json& args,RE::UI* ui,const Epoch& epoch,Deadline end,bool playable) {
    if (action==Action::toMenu)
        return playable?dispatch(nullptr,epoch,end):Sample::failed("worldUnavailable");
    if ((!playable && !ui->IsMenuOpen("Main Menu")) || ui->IsMenuOpen("MessageBoxMenu") ||
        ui->IsMenuOpen("Loading Menu") || ui->IsMenuOpen("RaceSex Menu"))
        return Sample::failed("saveMenuUnavailable");
    std::vector<Save> saves;
    auto result=list(saves,end);
    if (!result.error.empty() || action==Action::listSaves) return result;
    const auto& name=args.at("name").get_ref<const std::string&>();
    if (std::count_if(saves.begin(),saves.end(),[&](const Save& s){return s.name==name;})!=1)
        return Sample::failed("saveNotFound");
    const bool resume=action==Action::selectContinue || action==Action::resumeLatest;
    if (resume &&
        (saves.front().name!=name || result.value.at("latestAmbiguous")==true))
        return Sample::failed("latestSaveChangedOrAmbiguous");
    // On a cold start the VM can accept Game.LoadGame and remain in the
    // main menu. Use the real Continue item and re-check the observed save
    // on both sides of the game's own confirmation. Never auto-retry a load.
    if (resume && (action==Action::selectContinue || ui->IsMenuOpen("Main Menu"))) {
        auto reply=main_menu::execute(ui,action,epoch,end);
        if (reply.error.empty()) {
            reply.value["name"]=name;
            reply.value["function"]=action==Action::selectContinue?"selectContinue":"confirmContinue";
        }
        return reply;
    }
    return dispatch(&name,epoch,end);
}
}
