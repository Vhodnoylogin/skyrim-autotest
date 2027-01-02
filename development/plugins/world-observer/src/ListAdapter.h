#pragma once
#include "DialogAdapter.h"

namespace observer::world::lists {
using namespace ui_support;
inline constexpr auto journal="Journal Menu";
inline constexpr auto root="_root.QuestJournalFader.Menu_mc";
inline constexpr auto panel="_root.QuestJournalFader.Menu_mc.ConfigPanel";
inline constexpr auto conversation="_root.DialogueMenu_mc";
inline Observation observed;
struct TargetList {
    std::string menu;
    std::string path;
    std::string method;
    bool mcm=false,dialogue=false;
};
inline TargetList target(const std::string& name,const std::string& path) {
    if (name=="dialogue") return {"Dialogue Menu",std::string(conversation)+".TopicList","onSelectionClick",false,true};
    if (name=="mcm.mods") return {journal,std::string(panel)+"._modList","selectMod",true};
    if (name=="mcm.pages") return {journal,std::string(panel)+"._subList","selectPage",true};
    if (name=="mcm.options") return {journal,std::string(panel)+"._optionsList","selectOption",true};
    if (name=="inventory") return {"InventoryMenu","_root.Menu_mc.inventoryLists.itemList",""};
    return {name,path,""};
}
inline bool pathMatches(const std::string& name,const std::string& path) {
    return path.empty()?!target(name,path).path.empty():
        target(name,{}).path.empty() && validPath(path);
}
// SkyUI VR can keep the fader visible at frame 1 while the panel itself
// has zero opacity. Neither a populated list nor that flag proves it is open.
enum class Panel { absent, closed, open, changing, unknown };
constexpr Panel presentation(bool fader, bool visible, double alpha) {
    if (!fader || !visible || alpha==0) return Panel::closed;
    if (alpha==100) return Panel::open;
    return alpha>0 && alpha<100 ? Panel::changing : Panel::unknown;
}
static_assert(presentation(false,true,0)==Panel::closed &&
    presentation(true,true,0)==Panel::closed && presentation(true,false,100)==Panel::closed &&
    presentation(true,true,50)==Panel::changing && presentation(true,true,100)==Panel::open &&
    presentation(true,true,-1)==Panel::unknown);
inline Panel panelState(RE::GFxMovieView* movie) {
    const auto view=get(movie,panel);
    const auto fader=get(movie,"_root.ConfigPanelFader");
    if (!view.IsObject() && !fader.IsObject()) return Panel::absent;
    const auto outer=member(fader,"_visible");
    const auto inner=member(view,"_visible");
    const auto alpha=member(view,"_alpha");
    if (!outer.IsBool() || !inner.IsBool() || !alpha.IsNumber()) return Panel::unknown;
    return presentation(outer.GetBool(),inner.GetBool(),alpha.GetNumber());
}
inline bool usable(const Value& item) {
    auto enabled=member(item,"enabled");
    return !truth(member(item,"disabled")) && (enabled.IsUndefined() || truth(enabled));
}
// SkyUI SKI_ConfigBase option types and flags are shared by SE and VR.
// Zero/one describe layout, and flag 4 only allows key unmapping.
inline constexpr bool selectableOption(double type,double flags) {
    return (type==2 || type==3 || type==4 || type==5 || type==6 || type==7 || type==8) &&
        (flags==0 || flags==4);
}
static_assert(!selectableOption(0,0) && !selectableOption(1,0) && selectableOption(3,0) &&
    !selectableOption(3,1) && !selectableOption(3,2) && !selectableOption(3,3) &&
    selectableOption(7,4) && !selectableOption(3,5) && !selectableOption(9,0) &&
    !selectableOption(2.5,0) && !selectableOption(3,8));
inline json record(const Value& item,std::size_t n,bool option=false) {
    json row={{"index",n},{"enabled",usable(item)}};
    for (const auto* key:{"text","name","label","modName","pageName","strValue","formId","formID",
            "count","topicIndex","topicIsNew","modIndex","pageIndex","optionType","flags","numValue","value"}) {
        Value field=member(item,key);
        auto scalar=simple(field);
        if (scalar.contains("value")) row[key]=std::move(scalar.at("value"));
    }
    for (const auto* key:{"text","label","name","modName","pageName"}) {
        if (row.contains(key) && row.at(key).is_string() &&
            row.at(key).get_ref<const std::string&>().find_first_not_of(" \t\r\n")!=std::string::npos) {
            row["label"]=row.at(key);
            break;
        }
    }
    if (!row.contains("label") || !row.at("label").is_string() || row.at("label").empty()) {
        row["label"]=nullptr;
        row["enabled"]=false;
    }
    if (option && (!row.contains("optionType") || !row.at("optionType").is_number() ||
        !row.contains("flags") || !row.at("flags").is_number() ||
        !selectableOption(row.at("optionType").get<double>(),row.at("flags").get<double>()))) {
        row["enabled"]=false;
        row["reason"]=row.contains("optionType") && (row["optionType"]==0 || row["optionType"]==1)?
            "layout":"disabledHiddenOrUnknown";
    }
    return row;
}
inline json context(const TargetList& t,RE::GFxMovieView* movie) {
    json info=json::object();
    if (t.dialogue) {
        auto* topic=RE::MenuTopicManager::GetSingleton();
        if (topic) {
            auto speaker=topic->speaker.get();
            if (speaker) info["speaker"]=Hex(speaker->GetFormID());
        }
        info["state"]=simple(get(movie,std::string(conversation)+".eMenuState"));
        info["acceptingInput"]=truth(get(movie,std::string(conversation)+".bAllowProgress"));
    } else if (t.mcm) {
        const auto state=panelState(movie);
        info["visible"]=state==Panel::open;
        info["panelState"]=state==Panel::open?"open":state==Panel::closed?"closed":
            state==Panel::changing?"changing":state==Panel::absent?"absent":"unknown";
        info["state"]=simple(get(movie,std::string(panel)+"._state"));
        for (const char* list:{"_modList","_subList"}) {
            auto active=get(movie,std::string(panel)+"."+list+".listState.activeEntry");
            if (active.IsObject()) info[list]=record(active,0);
        }
    }
    return info;
}
inline Sample execute(RE::UI* ui,Action action,const json& args,const Epoch& epoch,Deadline end) {
    dialog::watch(ui);
    const auto name=args.at("name").get<std::string>();
    auto t=target(name,args.value("path",std::string{}));
    auto menu=ui->GetMenu(t.menu);
    if (!menu || !menu->OnStack() || !menu->uiMovie) return Sample::failed("listMenuUnavailable");
    auto* movie=menu->uiMovie.get();
    auto list=get(movie,t.path);
    auto entries=member(list,"entryList");
    if (!entries.IsArray()) return Sample::failed("listEntriesUnavailable");
    const auto count=entries.GetArraySize();
    const auto stamp=dialog::changes.any.load();
    if (count>1024) return Sample::failed("listTooLarge");
    json rows=json::array();
    for (std::uint32_t i=0;i<count;++i) {
        Value item;
        if (Clock::now()>=end || !entries.GetElement(i,&item) || !item.IsObject())
            return Sample::failed("listIncomplete");
        rows.push_back(record(item,i,t.method=="selectOption"));
    }
    auto selection=member(list,"selectedIndex");
    const auto active=context(t,movie);
    // SkyUI reports _state 1 while Papyrus is repopulating the next page.
    // The previous rows can still be present until the callback completes.
    const bool ready=!t.mcm || (active.at("visible")==true &&
        active.at("state").contains("value") && active.at("state").at("value")==0);
    const bool allowed=count>0 && ready && foreground(ui,menu.get()) && !ui->IsMenuOpen("MessageBoxMenu") &&
        !truth(member(list,"disableSelection")) && !truth(member(list,"listAnimating")) &&
        (!t.dialogue || (active.contains("speaker") && active.at("acceptingInput")==true));
    json info={{"name",name},{"menu",t.menu},{"path",t.path},{"context",active},{"entries",std::move(rows)},
               {"canActivate",allowed && !t.method.empty()},{"canSelect",allowed && selection.IsNumber()},
               {"selected",simple(selection)}};
    auto id=json::array({stamp,reinterpret_cast<std::uintptr_t>(menu.get()),info});
    if (action==Action::list) {
        info["observation"]=observed.record("list",epoch,std::move(id),Clock::now());
        return {std::move(info),nullptr};
    }
    auto valid=[&]{return before(epoch,end) && stamp==dialog::changes.any.load() && foreground(ui,menu.get()) &&
        !ui->IsMenuOpen("MessageBoxMenu");};
    if (!observed.consume(args.at("observation"),epoch,id,Clock::now())) return Sample::failed("listChanged");
    if (!allowed || !valid()) return Sample::failed("listNotInteractive");
    Value result;
    if (action==Action::leaveDialogue) {
        if (!t.dialogue) return Sample::failed("notDialogue");
        if (!movie->Invoke("_root.DialogueMenu_mc.onCancelPress",&result,nullptr,0))
            return Sample::failed("dialogueExitUnknown",true);
        return {json{{"dispatched",true}},nullptr};
    }
    const auto i=args.at("index").get<std::uint32_t>();
    const auto activate=args.value("activate",false);
    if (activate && t.method.empty()) return Sample::failed("activationUnavailable");
    if (i>=count || !selection.IsNumber() || info.at("entries").at(i).at("enabled")!=true)
        return Sample::failed("selectionUnavailable");
    const auto& row=info.at("entries").at(i);
    if (t.dialogue && !row.contains("topicIndex")) return Sample::failed("topicUnavailable");
    if (t.mcm && t.method=="selectMod" && !row.contains("modIndex")) return Sample::failed("modIndexUnavailable");
    if (t.mcm && t.method=="selectPage" && !row.contains("pageIndex")) return Sample::failed("pageIndexUnavailable");
    if (!movie->SetVariable((t.path+".selectedIndex").c_str(),Value(double(i))))
        return Sample::failed("selectionOutcomeUnknown",true);
    auto chosen=get(movie,t.path+".selectedEntry");
    auto pos=get(movie,t.path+".selectedIndex");
    if (!pos.IsNumber() || pos.GetNumber()!=i || !chosen.IsObject() || record(chosen,i,t.method=="selectOption")!=row || !valid())
        return Sample::failed("selectionNotVerified",true);
    if (activate) {
        auto method=std::string(t.dialogue?conversation:panel)+"."+t.method;
        auto argument=t.method=="selectOption"?Value(double(i)):chosen;
        if (!movie->Invoke(method.c_str(),&result,t.dialogue?nullptr:&argument,t.dialogue?0:1))
            return Sample::failed("activationOutcomeUnknown",true);
    }
    return {json{{"dispatched",true},{"selectionVerified",true},{"activationRequested",activate},{"entry",row}},nullptr};
}
inline Sample toggle(RE::UI* ui,Action action,const json& args,const Epoch& epoch,Deadline end,bool ready) {
    const auto open=args.at("open").get<bool>();
    const auto expected=args.at("expected").get<bool>();
    if (open==expected || ui->IsMenuOpen("MessageBoxMenu") || !before(epoch,end))
        return Sample::failed("invalidToggleState");
    auto menu=ui->GetMenu(journal);
    if (action==Action::journal) {
        auto* queue=RE::UIMessageQueue::GetSingleton();
        if (ui->IsMenuOpen(journal)!=expected || !queue || (open && !ready) ||
            (!open && (!menu || !foreground(ui,menu.get()) || !menu->uiMovie)))
            return Sample::failed("journalStateChanged");
        if (!open) {
            const auto state=panelState(menu->uiMovie.get());
            if (state!=Panel::absent && state!=Panel::closed) return Sample::failed("journalStateChanged");
        }
        queue->AddMessage(journal,open?RE::UI_MESSAGE_TYPE::kShow:RE::UI_MESSAGE_TYPE::kHide,nullptr);
    } else {
        if (!menu || !foreground(ui,menu.get()) || !menu->uiMovie) return Sample::failed("journalNotOpen");
        auto* movie=menu->uiMovie.get();
        const auto state=panelState(movie);
        if (state==Panel::absent || state==Panel::unknown) return Sample::failed("mcmNotInstalledOrReady");
        if (state!=(expected?Panel::open:Panel::closed) || !before(epoch,end))
            return Sample::failed("mcmStateChanged");
        Value result;
        if (!movie->Invoke((std::string(root)+(open?".ConfigPanelOpen":".ConfigPanelClose")).c_str(),&result,nullptr,0))
            return Sample::failed("mcmDispatchUnknown",true);
    }
    return {json{{"dispatched",true},{"requestedOpen",open}},nullptr};
}
}
