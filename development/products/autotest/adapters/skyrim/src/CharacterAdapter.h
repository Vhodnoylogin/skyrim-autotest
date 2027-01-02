#pragma once
#include "DialogAdapter.h"
#include <autotest/Range.h>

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
inline std::string controlKind(const std::string& callback) {
    if (callback=="ChangeSex" || callback=="ChangeGender") return "sex";
    if (callback=="ChangeHeadPreset") return "preset";
    if (callback=="ChangeWeight") return "weight";
    if (callback=="ChangeDoubleMorph") return "morph";
    if (callback=="ChangeHairColorPreset") return "hairColor";
    if (callback=="ChangeTintingMask") return "tint";
    if (callback=="ChangeFaceDetails") return "face";
    if (callback=="ChangePreset") return "partPreset";
    if (callback=="ChangeHeadPart") return "headPart";
    return "unsupported";
}
inline double number(const Value& v) {
    return v.IsNumber()?v.GetNumber():std::numeric_limits<double>::quiet_NaN();
}
inline bool index(double n) { return n>=0 && n<65536 && n==std::floor(n); }
// The stock RaceSex menu reserves -1 for the built-in sex switch.
// A missing or negative ID on any other slider stays unavailable.
inline constexpr bool builtInSwitch(std::string_view kind,double id) {
    return kind=="sex" && id==-1.0;
}
static_assert(builtInSwitch("sex",-1) && !builtInSwitch("sex",-2) && !builtInSwitch("weight",-1));
inline Observation selection;
inline Sample controls(const Editor& editor,RE::UI* ui,RE::IMenu* menu,Action action,const json& args,
                       const Epoch& epoch,Deadline end,RE::TESNPC* base,RE::TESRace* race) {
    const bool core=editor.core;
    const auto serial=dialog::changes.editor.load();
    json races=json::array(),sliders=json::array();
    auto scan=[&](const Value& entries,bool isRace) {
        if (!entries.IsArray() || entries.GetArraySize()>4096) return false;
        const auto size=entries.GetArraySize();
        for (std::uint32_t i=0;i<size;++i) {
            Value item;
            if (Clock::now()>=end || !entries.GetElement(i,&item) || !item.IsObject()) return false;
            auto label=text(member(item,"text"));
            if (label.empty() || label.size()>512) continue;
            const auto enabled=member(item,"enabled");
            const bool active=(enabled.IsUndefined() || truth(enabled)) && !truth(member(item,"disabled"));
            auto raceId=number(member(item,"raceID"));
            if (!core && isRace) raceId=i;
            if (isRace || (core && index(raceId) && member(item,"raceDescription").IsString())) {
                if (!index(raceId)) continue;
                races.push_back({{"label",label},{"index",races.size()},{"available",active},
                    {"editorId",static_cast<int>(raceId)},{"selected",truth(member(item,"equipState"))}});
                continue;
            }
            const auto callback=text(member(item,"callbackName"));
            if (callback.empty()) continue;
            const auto kind=controlKind(callback);
            const auto id=number(member(item,"sliderID"));
            const auto pos=number(member(item,"position"));
            const Range range{number(member(item,"sliderMin")),number(member(item,"sliderMax")),number(member(item,"interval"))};
            const bool sliderIdValid=index(id) || builtInSwitch(kind,id);
            const bool ok=kind!="unsupported" && sliderIdValid && range.valid() && std::isfinite(pos) && active;
            json row={{"index",sliders.size()},{"label",label},{"kind",kind},{"available",ok},
                      {"callback",callback},{"reason",ok?json(nullptr):json(!active?"disabled":kind=="unsupported"?
                         "unknownCallback":"invalidControlData")}};
            if (std::isfinite(pos)) row["value"]=pos;
            if (sliderIdValid) row["sliderId"]=static_cast<int>(id);
            if (range.valid()) row.update({{"min",range.minimum},{"max",range.maximum},{"step",range.step}});
            sliders.push_back(std::move(row));
        }
        return entries.GetArraySize()==size;
    };
    if (core) {
        if (!scan(editor.read("itemList.entryList"),false)) return Sample::failed("editorListUnavailable");
    } else if (!scan(editor.read("_SubList1.entryList"),true) || !scan(editor.read("_SubList2.entryList"),false))
        return Sample::failed("editorListUnavailable");
    if (races.empty() && sliders.empty()) return Sample::failed("editorControlsUnavailable");
    json view={{"editor",core?"RaceMenu":"stock"},{"races",std::move(races)},{"sliders",std::move(sliders)}};
    json id=json::array({serial,reinterpret_cast<std::uintptr_t>(menu),race->GetFormID(),
                         static_cast<int>(base->GetSex()),base->weight,view});
    if (action==Action::editorControls) {
        view["observation"]=selection.record("controls",epoch,std::move(id),Clock::now());
        return {std::move(view),nullptr};
    }
    const bool changeRace=action==Action::race;
    const auto& list=view.at(changeRace?"races":"sliders");
    const auto i=args.at("index").get<std::size_t>();
    if (i>=list.size() || !list[i].at("available").get<bool>()) return Sample::failed("controlUnavailable");
    const auto& row=list[i];
    const std::string callback=changeRace?"ChangeRace":row.at("callback").get<std::string>();
    const double value=changeRace?row.at("editorId").get<double>():args.at("value").get<double>();
    const double sliderId=changeRace?-1:row.at("sliderId").get<double>();
    if (!changeRace && !Range{row.at("min"),row.at("max"),row.at("step")}.accepts(value))
        return Sample::failed("outsideSliderRangeOrStep");
    if (!selection.consume(args.at("observation"),epoch,id,Clock::now())) return Sample::failed("editorControlsChanged");
    if (!before(epoch,end) || !foreground(ui,menu) || serial!=dialog::changes.editor.load() ||
        ui->IsMenuOpen("MessageBoxMenu") || dialog::naming.requested || dialog::naming.confirmed)
        return Sample::failed("editorNotReady");
    // The editor's GameDelegate passes two positional numbers to the engine.
    // Only observed, supported built-in callbacks may be invoked.
    Value argv[]{Value(callback.c_str()),Value("autotest-editor"),Value(value),Value(sliderId)},out;
    if (!editor.movie->Invoke("_global.flash.external.ExternalInterface.call",&out,argv,4))
        return Sample::failed("editorChangeOutcomeUnknown",true);
    return {json{{"dispatched",true},{"index",i},{"label",row.at("label")},{"value",value}},nullptr};
}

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
    if (naming.epoch!=epoch || naming.editor!=serial) naming={};
    if (action==Action::editorControls || action==Action::race || action==Action::slider)
        return controls(editor,ui,menu.get(),action,args,epoch,end,base,race);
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
