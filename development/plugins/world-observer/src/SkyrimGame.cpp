#include "WorldRuntime.h"
#include "SkyrimGame.h"
#include "MainMenuAdapter.h"
#include "SaveMenuAdapter.h"
#include "CharacterAdapter.h"
#include "FrameworkAdapter.h"
#include "ListAdapter.h"
#include "NotificationAdapter.h"
#include <future>
#include <memory>

namespace observer::world {
using namespace autotest;
namespace {
using namespace std::chrono_literals;
std::atomic<unsigned> waiting{0};

std::uint32_t reference(const json& id) { return id=="player" ? 0x14u : Form(id); }

json location(RE::TESObjectREFR* object) {
    const auto cell=object->GetParentCell();
    const auto world=object->GetWorldspace();
    const auto name=cell ? cell->GetFormEditorID() : nullptr;
    return {{"cell",cell ? json(Hex(cell->GetFormID())) : json(nullptr)},
            {"cellEditorId",name && *name ? json(name) : json(nullptr)},
            {"world",world ? json(Hex(world->GetFormID())) : json(nullptr)},
            {"attached",cell && cell->IsAttached()}};
}

bool blocked(RE::UI* ui) {
    for (const auto name:{"Main Menu","Loading Menu","RaceSex Menu","CalibrationOptionMenu",
                          "MessageBoxMenu","Fader Menu"})
        if (ui->IsMenuOpen(name)) return true;
    return false;
}

bool ready(RE::PlayerCharacter* player, RE::UI* ui) {
    if (!player || !ui || loading.load() || !generation.load() || ui->GameIsPaused() || blocked(ui)) return false;
    const auto cell=player->GetParentCell();
    if (!cell || !cell->IsAttached()) return false;
    const auto scene=StartScene(player,cell);
    return scene.player3D && !scene.playroom;
}

Sample scene(RE::PlayerCharacter* player,RE::UI* ui) {
    const auto playable=ready(player,ui);
    json value{{"ready",playable},{"loading",(generation.load()!=0 && loading.load()) || ui->IsMenuOpen("Loading Menu")},
               {"paused",ui->GameIsPaused()},{"mainMenu",ui->IsMenuOpen("Main Menu")},
               {"characterCreation",ui->IsMenuOpen("RaceSex Menu")},{"modal",ui->IsMenuOpen("MessageBoxMenu")},
               {"player",nullptr}};
    if (player && !loading.load() && generation.load() && !value.at("mainMenu").get<bool>()) {
        value["player"]=Hex(player->GetFormID());
        value.update(location(player));
    }
    return {std::move(value),nullptr};
}

Sample spatial(Action action,const json& args,const Epoch& expected,Deadline end) {
    const auto id=reference(args.at("ref"));
    Query query;
    if(action==Action::pose) query.refs.push_back(id);
    else query.nodes.push_back({id,args.at("name").get<std::string>(),args.value("firstPerson",false)});
    auto raw=Snapshot(query,expected.generation,
                      std::chrono::duration_cast<std::chrono::nanoseconds>(end.time_since_epoch()).count());
    const auto& row=raw.at(action==Action::pose?"refs":"nodes").at(0);
    if (row.at("status")!="available") return Sample::failed(row.value("reason",std::string("unavailable")));
    const auto object=Ref(id);
    if (!object || object->IsDeleted()) return Sample::failed("referenceUnavailable");
    json value=location(object);
    value.update({{"ref",Hex(id)},{"distanceUnit","skyrim_engine_units"},
                  {"sample",raw.at("sampleId")},{"frame",raw.at("producerFrame")}});
    if (action==Action::pose) {
        for (auto name:{"position","anglesRadians","scale","disabled","loaded3D"}) value[name]=row.at(name);
        value["space"]="reference";
    } else {
        value["space"]="node";
        value["name"]=row.at("name");
        value["firstPerson"]=row.at("firstPerson");
        value["worldTransform"]=row.at("world");
        value["localTransform"]=row.at("local");
    }
    return {std::move(value),std::move(raw)};
}

Sample inventory(Action action,const json& arguments,RE::PlayerCharacter* player,RE::UI* ui,
                 const Epoch& expected,Deadline end) {
    const auto id=Form(arguments.at("item"));
    const auto form=RE::TESForm::LookupByID(id);
    auto* item=form && form->IsInventoryObject() && !form->IsDeleted() ? form->As<RE::TESBoundObject>() : nullptr;
    if (!item) return Sample::failed("itemUnavailable");
    const auto count=[&]{
        const auto items=player->GetInventoryCounts([item](RE::TESBoundObject& obj){return &obj==item;},true);
        const auto found=items.find(item);
        return found==items.end()?0:found->second;
    };
    const auto before=count();
    if (before<0) return Sample::failed("invalidItemCount");
    json value{{"item",Hex(id)},{"count",before}};
    if (action==Action::add) {
        const auto quantity=arguments.at("quantity").get<int>();
        if (before>INT32_MAX-quantity) return Sample::failed("countOverflow");
        if (!ready(player,ui) || generation.load()!=expected.generation || Clock::now()>=end)
            return Sample::failed("writePreconditionChanged");
        player->AddObjectToContainer(item,nullptr,quantity,nullptr);
        if (loading.load() || generation.load()!=expected.generation || Clock::now()>=end)
            return Sample::failed("writeInterrupted",true);
        const auto after=count();
        if (after!=before+quantity) return Sample::failed("writeNotConfirmed",true);
        value.update({{"before",before},{"count",after},{"added",quantity}});
    }
    return {std::move(value),nullptr};
}

Sample onMain(Action action,const json& args,const Epoch& expected,Deadline end) {
    if (session!=expected.session || generation.load()!=expected.generation) return Sample::failed("staleGeneration");
    if (Clock::now()>=end) return Sample::failed("deadline");
    const auto ui=RE::UI::GetSingleton();
    if (!ui) return Sample::failed("uiUnavailable");
    if (action==Action::framework || action==Action::frameworkToggle) return framework::execute(action,args,expected,end);
    if (action==Action::dialog || action==Action::answer) return dialog::execute(ui,action,args,expected,end);
    if (action==Action::dismissTutorial) return dialog::dismissTutorial(ui,args,expected,end);
    if (action==Action::surface) return ui_support::inspect(ui,args,end);
    if (action==Action::intro) return intro::inspect(ui);
    if (action==Action::resetIntro) return intro::restore();
    if (action==Action::mainMenu || action==Action::openLoad || action==Action::selectNew || action==Action::confirmNew ||
        action==Action::selectQuit || action==Action::confirmQuit || action==Action::skipIntro)
        return main_menu::execute(ui,action,expected,end);
    if (action==Action::snapshot) {
        json names=json::array(),layers=json::array();
        if (ui->menuStack.size()>128) return Sample::failed("menuStackLimit");
        bool complete=true;
        for (const auto& window:ui->menuStack) {
            if (!window) return Sample::failed("menuStackChanged");
            const char* name=nullptr;
            bool ambiguous=false;
            for (const auto& entry:ui->menuMap) {
                if (entry.second.menu.get()!=window.get()) continue;
                if (name) { ambiguous=true; break; }
                name=entry.first.c_str();
            }
            json layer={{"index",layers.size()},{"name",nullptr},{"modal",window->Modal()},
                        {"movie",static_cast<bool>(window->uiMovie)},
                        {"movieAsset",ui_support::movieAsset(window->uiMovie.get())}};
            if (!ambiguous && name && *name && std::strlen(name)<=256 && ui_support::utf8(name)) {
                names.push_back(name);
                layer["name"]=name;
            } else {
                complete=false;
                layer["reason"]=ambiguous?"ambiguousMenuName":"unresolvedMenuName";
            }
            layers.push_back(std::move(layer));
        }
        dialog::watch(ui);
        dialog::tutorial.reset();
        if (complete && !layers.empty() && layers.back().at("name")=="Tutorial Menu") {
            auto id=dialog::tutorialIdentity(ui);
            if (!id.is_null() && ui_support::before(expected,end))
                layers.back()["dismissObservation"]=dialog::tutorial.record("tutorial",expected,std::move(id),Clock::now());
        }
        return {json{{"menus",std::move(names)},{"layers",std::move(layers)},{"complete",complete},
                     {"paused",ui->GameIsPaused()},{"modal",ui->IsModalMenuOpen()}},nullptr};
    }
    if (action==Action::menu) {
        const auto name=args.at("name").get<std::string>();
        return {json{{"name",name},{"open",ui->IsMenuOpen(name)},{"paused",ui->GameIsPaused()}},nullptr};
    }
    const auto player=RE::PlayerCharacter::GetSingleton();
    if (action==Action::notifications) return notifications::observe(ui,expected,end);
    if (action==Action::list || action==Action::choose || action==Action::leaveDialogue)
        return lists::execute(ui,action,args,expected,end);
    if (action==Action::journal || action==Action::mcm) return lists::toggle(ui,action,args,expected,end,ready(player,ui));
    if (action==Action::editorControls || action==Action::race || action==Action::slider ||
        action==Action::character || action==Action::finishEditor || action==Action::showName ||
        action==Action::nameEditor) return character::execute(ui,player,action,args,expected,end);
    if (action==Action::listSaves || action==Action::showAll || action==Action::selectLoad || action==Action::loadSave ||
        action==Action::selectContinue || action==Action::resumeLatest || action==Action::toMenu)
        return save_menu::execute(action,args,ui,expected,end,ready(player,ui));
    if (action==Action::scene) {
        // Alternative starts can omit NewGame. Establish the initial generation
        // exactly once, invalidate the stale request, then require a fresh read.
        if (expected.generation==0 && TryInitialWorld(
                std::chrono::duration_cast<std::chrono::nanoseconds>(end.time_since_epoch()).count()))
            return Sample::failed("generationChanged");
        return scene(player,ui);
    }
    if (!player || loading.load() || !expected.generation || blocked(ui))
        return Sample::failed("worldUnavailable");
    if (action==Action::pose || action==Action::node) return spatial(action,args,expected,end);
    if (action==Action::count || action==Action::add) return inventory(action,args,player,ui,expected,end);
    return Sample::failed("unsupportedAction");
}

struct Task {
    std::atomic<bool> claimed{false};
    std::promise<Sample> result;
    ~Task() { --waiting; }
};
}  // namespace

Epoch SkyrimGame::epoch() const { return {session,generation.load()}; }
Json SkyrimGame::identity() const {
    const auto v=REL::Module::get().version();
    return {{"game","Skyrim"},{"edition",Target==Edition::se?"SE/AE":"VR"},
            {"runtime",std::to_string(v[0])+"."+std::to_string(v[1])+"."+std::to_string(v[2])+"."+std::to_string(v[3])},
            {"distanceUnit","skyrim_engine_units"},{"orientationUnit","radians"},
            {"referenceSyntax","player or 0x followed by 1..8 hex digits"},
            {"itemSyntax","nonzero 0x runtime FormID of an inventory item"},
            {"frameAvailable",Target==Edition::vr},{"menuNames","exact names registered with the game's UI"}};
}
std::string SkyrimGame::unavailable(Action action) const {
    if ((action==Action::dialog || action==Action::answer) && !dialog::supported()) return "messageBoxApiUnavailable";
    if (!SKSE::GetTaskInterface()) return "gameTaskQueueUnavailable";
    if (action==Action::framework || action==Action::frameworkToggle) return framework::Api{}.missing();
    return {};
}
void SkyrimGame::check(Action action, const Json& args) const {
    if ((action==Action::list || action==Action::choose) &&
        !lists::pathMatches(args.at("name"),args.value("path",std::string{}))) throw std::invalid_argument("invalidListPath");
    if (action==Action::leaveDialogue && args.at("name")!="dialogue") throw std::invalid_argument("notDialogue");
    if (args.contains("path") && !ui_support::validPath(args.at("path").get<std::string>())) throw std::invalid_argument("invalidUiPath");
    if (args.contains("ref")) (void)reference(args.at("ref"));
    if (args.contains("item")) (void)Form(args.at("item"));
}
Sample SkyrimGame::perform(Action action,Json args,Epoch expected,Deadline end) {
    auto* tasks=SKSE::GetTaskInterface();
    if (!tasks) return Sample::failed("gameTaskQueueUnavailable");
    // A stalled game cannot accumulate tasks indefinitely. The cap includes
    // abandoned tasks that the engine has not yet removed from its own queue.
    auto job=std::make_shared<Task>();
    if (waiting.fetch_add(1)>=4) return Sample::failed("taskCapacity");
    auto future=job->result.get_future();
    const bool modifies=describe(action).modifies;
    if (modifies) end=std::min(end,Clock::now()+500ms);
    tasks->AddTask([job,action,modifies,args=std::move(args),expected=std::move(expected),end] {
        if (job->claimed.exchange(true)) return;
        try {
            auto sample=onMain(action,args,expected,end);
            if (sample.error.empty()) {
                sample.value["observedNs"]=Now();
                if (!sample.value.contains("frame")) sample.value["frame"]=Frame();
            }
            job->result.set_value(std::move(sample));
        } catch (...) {
            job->result.set_value(Sample::failed("gameTaskFailed",modifies));
        }
    });
    if (future.wait_until(end)==std::future_status::ready) return future.get();
    const bool started=job->claimed.exchange(true);
    return Sample::failed(started?"taskResultUnknown":"expiredBeforeStart",started && modifies);
}
}  // namespace observer::world
