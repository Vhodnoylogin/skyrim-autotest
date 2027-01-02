#pragma once
#include "WorldRuntime.h"
#include "autotest/Game.h"
#include <cmath>
#include "IntroAdapter.h"

namespace observer::world::main_menu {
using namespace autotest;
using Value = RE::GFxValue;
inline constexpr auto prefix="_root.MenuHolder.Menu_mc.";
inline json entry(const Value& row) {
    Value text,index,disabled;
    if (!row.IsObject() || !row.GetMember("text",&text) || !text.IsString() ||
        !text.GetString() || !*text.GetString() || !row.GetMember("index",&index) ||
        !index.IsNumber() || !row.GetMember("disabled",&disabled) || !disabled.IsBool()) return nullptr;
    const double n=index.GetNumber();
    if (!std::isfinite(n) || n<0 || n>INT32_MAX || n!=std::floor(n)) return nullptr;
    return {{"text",text.GetString()},{"index",static_cast<int>(n)},{"disabled",disabled.GetBool()}};
}

inline Sample execute(RE::UI* ui,Action action,const Epoch& epoch,Deadline end) {
    auto menu=ui->GetMenu("Main Menu");
    if (!menu || !menu->OnStack() || !menu->uiMovie) return Sample::failed("mainMenuUnavailable");
    auto movie=menu->uiMovie;
    auto path=[](const char* field){return std::string(prefix)+field;};
    auto read=[&](const char* field) {
        Value v;
        movie->GetVariable(&v,path(field).c_str());
        return v;
    };
    auto state=[&]()->std::string {
        auto current=read("strCurrentState");
        return current.IsString() && current.GetString()?current.GetString():"";
    };
    const auto before=state();
    const bool browser=before=="SaveLoad" || before=="SaveLoadConfirm" || before=="CharacterLoad" || before=="CharacterSelection";
    if (before!="Main" && before!="MainConfirm" && !(browser && action==Action::mainMenu)) return Sample::failed("unsupportedMainMenuState");
    auto list=read("MainList.entryList");
    if (!list.IsArray() || !list.GetArraySize() || list.GetArraySize()>32)
        return Sample::failed("mainMenuListUnavailable");
    json rows=json::array();
    const bool quit=action==Action::selectQuit || action==Action::confirmQuit;
    const json newEntry={{"text","$NEW"},{"index",1},{"disabled",false}};
    const json quitEntry={{"text","$QUIT"},{"index",Target==Edition::vr?7:9},{"disabled",false}};
    const bool resume=action==Action::selectContinue || action==Action::resumeLatest;
    const json continueEntry={{"text","$CONTINUE"},{"index",0},{"disabled",false}};
    const json loadEntry={{"text","$LOAD"},{"index",2},{"disabled",false}};
    const bool load=action==Action::openLoad;
    const auto& target=quit?quitEntry:(resume?continueEntry:(load?loadEntry:newEntry));
    int position=-1;
    const auto length=list.GetArraySize();
    for (std::uint32_t i=0;i<length;++i) {
        Value value;
        if (!list.GetElement(i,&value)) return Sample::failed("mainMenuListChanged");
        auto row=entry(value);
        if (row.is_null()) return Sample::failed("unsupportedMainMenuEntry");
        if (row==target) position=position==-1?static_cast<int>(i):-2;
        rows.push_back(std::move(row));
    }
    auto selected=[&]{return entry(read("MainList.selectedEntry"))==target;};
    const auto current=entry(read("MainList.selectedEntry"));
    if (state()!=before || list.GetArraySize()!=length) return Sample::failed("mainMenuChanged");
    if (action==Action::mainMenu)
        return {json{{"state",before},{"entries",std::move(rows)},{"newSelected",current==newEntry},{"quitSelected",current==quitEntry},{"continueSelected",current==continueEntry},{"loadSelected",current==loadEntry},{"selected",current}},nullptr};
    auto safe=[&] {
        // VR's main menu may itself be modal. Only overlays above it can intercept input.
        bool found=false;
        for (const auto& layer:ui->menuStack) {
            if (!layer) return false;
            if (layer.get()==menu.get()) found=true;
            else if (found && layer->Modal()) return false;
        }
        return found && Clock::now()<end && epoch.generation==generation.load() && menu->OnStack() &&
            !ui->IsMenuOpen("MessageBoxMenu") && !ui->IsMenuOpen("Loading Menu") &&
            state()==before;
    };
    if (position<0 || !safe()) return Sample::failed(quit?"quitUnavailable":resume?"continueUnavailable":load?"loadUnavailable":"newGameUnavailable");
    Value result;
    if ((action==Action::selectNew || action==Action::selectQuit || load || action==Action::selectContinue) && before=="Main") {
        if (!movie->SetVariable(path("MainList.selectedIndex").c_str(),Value(double(position))) ||
            !selected() || !safe()) return Sample::failed("selectionNotConfirmed",true);
        Value arg(0.0);
        if (!movie->Invoke(path("MainList.onItemPress").c_str(),&result,&arg,1))
            return Sample::failed("selectionOutcomeUnknown",true);
    } else if ((action==Action::confirmNew || action==Action::confirmQuit ||
                action==Action::resumeLatest || action==Action::skipIntro)
               && before=="MainConfirm" && current==target && selected()) {
        if (action==Action::skipIntro && !intro::arm()) return Sample::failed("vanillaQuickStartUnavailable");
        if (!movie->Invoke(path("onAcceptPress").c_str(),&result,nullptr,0))
            return Sample::failed("confirmationOutcomeUnknown",true);
    } else return Sample::failed("wrongMainMenuSelection");
    // Only a later observation can establish that the transition finished.
    return {json{{"dispatched",true}},nullptr};
}
}
