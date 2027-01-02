#pragma once
#include "WorldRuntime.h"
#include "MainMenuAdapter.h"
#include "UiSupport.h"
#include "SaveIdentity.h"
#include <fstream>
#include "autotest/Game.h"
#include <filesystem>
#include <algorithm>
#include <optional>

namespace observer::world::save_menu {
using namespace autotest;
namespace fs=std::filesystem;
struct Save {
    std::string name;
    fs::file_time_type modified;
    std::uintmax_t bytes;
    fs::path file;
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
        saves.push_back({std::string(name.begin(),name.end()),when,bytes,f.path()});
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

// Resolve the index the game itself uses for LoadGame. Sorting ESS timestamps
// cannot reproduce the menu's active character filter or batch population.
struct Browser {
    using Value=RE::GFxValue;
    static inline const std::string base=main_menu::prefix;
    static inline const std::string listPath=base+"SaveLoadListHolder.SaveLoadList_mc";
    RE::GFxMovieView* movie;
    std::string state() const { return ui_support::text(ui_support::get(movie,base+"strCurrentState")); }
    Value listField(const char* field) const { return ui_support::get(movie,listPath+"."+field); }
    bool selected(std::size_t index) const {
        const auto value=listField("selectedIndex");
        return value.IsNumber() && value.GetNumber()==index;
    }
    json order() const {
        const auto current=state();
        json view={{"state",current},{"ready",false}};
        if (current!="SaveLoad" && current!="SaveLoadConfirm") return view;
        auto list=listField("entryList");
        if (!list.IsArray()) return view;
        const auto count=list.GetArraySize();
        view["visibleCount"]=count;
        if (!count || count>4096 ||
            ui_support::truth(ui_support::get(movie,base+"SaveLoadListHolder.isShowingCharacterList"))) return view;
        // Scaleform sorts the entries separately. BGSSaveLoadManager::saveGameList
        // can have the opposite order. Labels can be truncated to the same text.
        json numbers=json::array();
        for (std::uint32_t i=0;i<count;++i) {
            Value row;
            if (!list.GetElement(i,&row) || !row.IsObject()) return view;
            const auto number=ui_support::member(row,"fileNum");
            if (!number.IsNumber() || !(number.GetNumber()>=0 && number.GetNumber()<=UINT32_MAX) ||
                number.GetNumber()!=std::floor(number.GetNumber())) return view;
            numbers.push_back(static_cast<std::uint32_t>(number.GetNumber()));
        }
        if (state()!=current || list.GetArraySize()!=count) return view;
        view["ready"]=true;
        view["numbers"]=std::move(numbers);
        return view;
    }
};
inline std::vector<std::uint32_t> fileNumbers(const std::vector<Save>& saves,Deadline end) {
    // An incomplete set cannot prove uniqueness across multiple characters.
    std::vector<std::uint32_t> ids;
    for (const auto& file:saves) {
        if (Clock::now()>=end) return {};
        std::ifstream stream(file.file,std::ios::binary);
        char bytes[27];
        if (!stream.read(bytes,sizeof(bytes))) return {};
        auto id=headerNumber({bytes,sizeof(bytes)},file.bytes);
        if (!id) return {};
        ids.push_back(*id);
    }
    return ids;
}
inline Sample showAll(RE::UI* ui,const Epoch& epoch,Deadline end) {
    using namespace ui_support;
    auto menu=ui->GetMenu("Main Menu");
    if (!menu || !menu->uiMovie) return Sample::failed("mainMenuUnavailable");
    Browser browser{menu->uiMovie.get()};
    auto valid=[&] {
        return browser.state()=="CharacterSelection" &&
            truth(get(browser.movie,Browser::base+"SaveLoadListHolder.isShowingCharacterList")) &&
            foreground(ui,menu.get()) && !ui->IsMenuOpen("MessageBoxMenu") &&
            !truth(browser.listField("disableSelection")) && !truth(browser.listField("listAnimating")) &&
            before(epoch,end);
    };
    if (!valid()) return Sample::failed("characterFilterUnavailable");
    auto entries=browser.listField("entryList");
    if (!entries.IsArray() || entries.GetArraySize()>4096) return Sample::failed("characterFilterUnavailable");
    auto all=[](const Value& item) {
        auto id=member(item,"id");
        return text(member(item,"text"))=="$ShowAllSave" && id.IsNumber() &&
            id.GetNumber()==4294967295.0 && !truth(member(item,"disabled"));
    };
    std::optional<std::uint32_t> index;
    for (std::uint32_t i=0;i<entries.GetArraySize();++i) {
        Value item;
        if (!entries.GetElement(i,&item) || !item.IsObject()) return Sample::failed("characterFilterUnavailable");
        if (!all(item)) continue;
        if (index) return Sample::failed("ambiguousCharacterFilter");
        index=i;
    }
    if (!index || !valid()) return Sample::failed("allSavesUnavailable");
    if (!browser.movie->SetVariable((Browser::listPath+".selectedIndex").c_str(),Value(double(*index))) ||
        !browser.selected(*index) || !all(browser.listField("selectedEntry")) || !valid())
        return Sample::failed("characterFilterNotVerified",true);
    Value out,argument(0.0);
    if (!browser.movie->Invoke((Browser::listPath+".onItemPress").c_str(),&out,&argument,1))
        return Sample::failed("characterFilterOutcomeUnknown",true);
    return {json{{"dispatched",true},{"index",*index}},nullptr};
}
struct Choice {
    Epoch epoch;
    std::string name;
    fs::file_time_type modified;
    std::uintmax_t bytes;
    std::size_t index;
    std::uint32_t number;
    const RE::GFxMovieView* movie;
    Clock::time_point expires;
};
inline std::optional<Choice> pending;

inline Sample named(RE::UI* ui,const std::vector<Save>& saves,std::size_t fileIndex,
                    bool selecting,const Epoch& epoch,Deadline end) {
    const auto& file=saves.at(fileIndex);
    auto menu=ui->GetMenu("Main Menu");
    if (!menu || !menu->uiMovie) return Sample::failed("mainMenuUnavailable");
    Browser browser{menu->uiMovie.get()};
    auto view=browser.order();
    if (view.at("state")!=(selecting?"SaveLoad":"SaveLoadConfirm"))
        return Sample::failed("wrongLoadMenuState");
    if (!view.at("ready").get<bool>()) return Sample::failed("loadListNotReady");
    auto ids=fileNumbers(saves,end);
    if (ids.empty()) return Sample::failed("incompleteSaveHeaders");
    const auto numbers=view.at("numbers").get<std::vector<std::uint32_t>>();
    const auto index=visibleIndex(ids,numbers,ids[fileIndex]);
    if (!index) return Sample::failed("saveRowMissingOrAmbiguous");
    const auto i=*index;
    auto valid=[&] {
        return ui_support::foreground(ui,menu.get()) && !ui->IsMenuOpen("MessageBoxMenu") &&
            browser.order()==view && ui_support::before(epoch,end);
    };
    if (!valid()) return Sample::failed("loadListChanged");
    RE::GFxValue out;
    if (selecting) {
        pending.reset();
        if (ui_support::truth(browser.listField("disableSelection")) ||
            ui_support::truth(browser.listField("listAnimating"))) return Sample::failed("loadListNotInteractive");
        if (!browser.movie->SetVariable((Browser::listPath+".selectedIndex").c_str(),RE::GFxValue(double(i))) ||
            !browser.selected(i) || !valid()) return Sample::failed("loadSelectionNotVerified",true);
        RE::GFxValue argument(0.0);
        if (!browser.movie->Invoke((Browser::listPath+".onItemPress").c_str(),&out,&argument,1))
            return Sample::failed("loadSelectionOutcomeUnknown",true);
        pending=Choice{epoch,file.name,file.modified,file.bytes,i,ids[fileIndex],browser.movie,Clock::now()+std::chrono::seconds(30)};
    } else {
        if (!pending || pending->epoch!=epoch || pending->index!=i || pending->number!=ids[fileIndex] || pending->movie!=browser.movie ||
            pending->name!=file.name || pending->modified!=file.modified || pending->bytes!=file.bytes ||
            pending->expires<Clock::now() || !browser.selected(i)) return Sample::failed("loadSelectionChanged");
        pending.reset();
        if (!browser.movie->Invoke((Browser::base+"onAcceptPress").c_str(),&out,nullptr,0))
            return Sample::failed("confirmationOutcomeUnknown",true);
    }
    return {json{{"dispatched",true},{"name",file.name},{"index",i},{"fileNum",ids[fileIndex]},
        {"function",selecting?"selectLoad":"confirmLoad"}},nullptr};
}

inline Sample execute(Action action,const json& args,RE::UI* ui,const Epoch& epoch,Deadline end,bool playable) {
    if (action==Action::toMenu)
        return playable?dispatch(nullptr,epoch,end):Sample::failed("worldUnavailable");
    if ((!playable && !ui->IsMenuOpen("Main Menu")) || ui->IsMenuOpen("MessageBoxMenu") ||
        ui->IsMenuOpen("Loading Menu") || ui->IsMenuOpen("RaceSex Menu"))
        return Sample::failed("saveMenuUnavailable");
    if (action==Action::showAll) return showAll(ui,epoch,end);
    std::vector<Save> saves;
    auto result=list(saves,end);
    if (!result.error.empty()) return result;
    if (action==Action::listSaves) {
        auto menu=ui->GetMenu("Main Menu");
        if (menu && menu->OnStack() && menu->uiMovie) {
            auto visible=Browser{menu->uiMovie.get()}.order();
            if (visible.contains("numbers")) {
                const auto numbers=visible.at("numbers").get<std::vector<std::uint32_t>>();
                visible.erase("numbers");
                auto ids=fileNumbers(saves,end);
                visible["headersVerified"]=!ids.empty();
                auto& rows=result.value.at("saves");
                for (std::size_t i=0;i<rows.size() && i<ids.size();++i) {
                    rows.at(i)["fileNum"]=ids[i];
                    if (auto index=visibleIndex(ids,numbers,ids[i])) rows.at(i)["menuIndex"]=*index;
                }
            }
            result.value["browser"]=std::move(visible);
        }
        return result;
    }
    const auto& name=args.at("name").get_ref<const std::string&>();
    if (std::count_if(saves.begin(),saves.end(),[&](const Save& s){return s.name==name;})!=1)
        return Sample::failed("saveNotFound");
    if (action==Action::selectLoad || (action==Action::loadSave && ui->IsMenuOpen("Main Menu")))
        return named(ui,saves,std::find_if(saves.begin(),saves.end(),[&](const Save& s){return s.name==name;})-saves.begin(),
            action==Action::selectLoad,epoch,end);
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
