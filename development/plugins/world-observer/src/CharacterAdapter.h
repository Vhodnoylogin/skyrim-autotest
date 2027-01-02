#pragma once
#include "DialogAdapter.h"

namespace observer::world::character {
using namespace ui_support;
inline constexpr auto prefix="_root.RaceSexMenuBaseInstance.RaceSexPanelsInstance.";
struct Editor {
    RE::GFxMovieView* movie;
    bool core=false,stock=false,known=false;
    std::string entry;
    explicit Editor(RE::GFxMovieView* m):movie(m) {
        if (!movie) return;
        core=text(read("bottomBar._name"))=="bottomBar";
        stock=text(read("NameEntryInstance._name"))=="NameEntryInstance";
        if (core==stock) return;
        entry=core?"textEntry":"NameEntryInstance";
        known=text(read(entry+"._name"))==entry &&
              text(read(entry+".TextInputInstance._name"))=="TextInputInstance";
    }
    std::string path(const std::string& field) const {return prefix+field;}
    Value read(const std::string& name) const {return get(movie,path(name));}
    bool shown() const {
        if (!known) return false;
        if (core) return truth(read(entry+"._visible")) && truth(read(entry+".enabled"));
        auto mode=read("Mode");
        return mode.IsNumber() && mode.GetNumber()==0.0;
    }
    bool invoke(const std::string& name,Value arg) const {
        Value result;
        return movie->Invoke(path(name).c_str(),&result,&arg,1);
    }
};
inline json appearance(RE::TESNPC* base) {
    json heads=json::array(),morphs=nullptr,parts=nullptr;
    if (base->headParts && base->numHeadParts>0) {
        for (int i=0;i<base->numHeadParts;++i)
            if (auto* part=base->headParts[i]) heads.push_back(Hex(part->GetFormID()));
    }
    if (auto* face=base->faceData) {
        morphs=json::array();
        for (float value:face->morphs) {
            if (std::isfinite(value) && std::abs(value)<1000) morphs.push_back(value);
            else morphs.push_back(nullptr);
        }
        parts=face->parts;
    }
    const auto& c=base->bodyTintColor;
    return {{"headParts",std::move(heads)},{"morphs",std::move(morphs)},{"parts",std::move(parts)},
            {"bodyColor",{c.red,c.green,c.blue}}};
}
inline Sample execute(RE::UI* ui,RE::PlayerCharacter* player,Action action,const json& args,const Epoch& epoch,Deadline end) {
    dialog::watch(ui);
    auto menu=ui->GetMenu("RaceSex Menu");
    const bool open=menu && menu->OnStack();
    if (!player || (!open && (!epoch.generation || loading.load())) || ui->IsMenuOpen("Main Menu") ||
        ui->IsMenuOpen("Loading Menu")) return Sample::failed("characterUnavailable");
    auto* base=player->GetActorBase();
    auto* race=player->GetRace();
    if (!base || !race || !std::isfinite(base->weight)) return Sample::failed("characterDataUnavailable");
    Editor editor(open?menu->uiMovie.get():nullptr);
    auto& naming=dialog::naming;
    const auto serial=dialog::changes.editor.load();
    const bool confirmed=naming.confirmed && naming.epoch==epoch && naming.editor==serial;
    if (action==Action::character) {
        const auto* name=player->GetName();
        const auto* raceName=race->GetName();
        json value={{"open",open},{"editor",!open?"closed":!editor.known?"unknown":editor.core?"RaceMenu":"stock"},
            {"name",name && utf8(name)?name:""},{"race",Hex(race->GetFormID())},
            {"raceName",raceName && utf8(raceName)?raceName:""},{"sex",static_cast<int>(base->GetSex())},
            {"weight",base->weight},{"appearance",appearance(base)},{"finishConfirmed",open && confirmed},
            {"nameVisible",editor.shown()},{"nameRequested",open && confirmed && naming.shown},
            {"nameReady",open && confirmed && editor.shown() && !ui->IsMenuOpen("MessageBoxMenu")}};
        if (editor.known) value["mode"]=simple(editor.read("Mode"));
        return {std::move(value),nullptr};
    }
    if (!open || !editor.known) return Sample::failed("unsupportedCharacterEditor");
    auto safe=[&] {return before(epoch,end) && !ui->IsMenuOpen("MessageBoxMenu") &&
        foreground(ui,menu.get()) && serial==dialog::changes.editor.load();};
    if (!safe()) return Sample::failed("editorNotForeground");
    if (action==Action::finishEditor) {
        if (confirmed || (naming.epoch==epoch && naming.editor==serial && naming.requested))
            return Sample::failed("finishAlreadyRequested");
        naming={serial,true,false,false,epoch};
        if (!editor.invoke("onDoneClicked",Value(0.0))) return Sample::failed("finishOutcomeUnknown",true);
    } else if (action==Action::showName) {
        if (!confirmed || naming.shown || editor.shown()) return Sample::failed("namePromptNotExpected");
        naming.shown=true;
        bool enabled=editor.core?editor.invoke("ShowTextEntry",Value(true)):
            editor.movie->SetVariable(editor.path("bShowTextEntry").c_str(),Value(true));
        if (!enabled || !safe() || !editor.invoke("ShowTextEntryField",Value(0.0)))
            return Sample::failed("namePromptOutcomeUnknown",true);
    } else if (action==Action::nameEditor) {
        if (!confirmed || !editor.shown()) return Sample::failed("nameEntryNotReady");
        const auto& name=args.at("name").get_ref<const std::string&>();
        if (name.size()>64 || name.find_first_not_of(" ")==std::string::npos ||
            name.find_first_of("\\/:*?\"<>|")!=std::string::npos) return Sample::failed("invalidCharacterName");
        const auto field=editor.entry+".TextInputInstance.text";
        if (!editor.movie->SetVariable(editor.path(field).c_str(),Value(name.c_str())) ||
            text(editor.read(field))!=name || !safe() || !editor.shown())
            return Sample::failed("nameNotVerified",true);
        naming.confirmed=false;
        if (editor.core) {
            if (!editor.invoke(editor.entry+".onAccept",Value(0.0))) return Sample::failed("nameOutcomeUnknown",true);
        } else {
            Value argsIn[]{Value("ChangeName"),Value("autotest-name"),Value(name.c_str())},result;
            if (!editor.movie->Invoke("_global.flash.external.ExternalInterface.call",&result,argsIn,3))
                return Sample::failed("nameOutcomeUnknown",true);
        }
    } else return Sample::failed("unsupportedCharacterAction");
    return {json{{"dispatched",true}},nullptr};
}
}
