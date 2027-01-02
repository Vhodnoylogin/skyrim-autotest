#include "autotest/Execution.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>

namespace autotest {
namespace {
using Type = ArgumentType;
constexpr Argument pose[]{{"ref",Type::text}};
constexpr Argument node[]{{"ref",Type::text},{"name",Type::text},{"firstPerson",Type::flag,false}};
constexpr Argument menu[]{{"name",Type::text}};
constexpr Argument item[]{{"item",Type::text}};
constexpr Argument add[]{{"item",Type::text},{"quantity",Type::quantity}};
constexpr Argument load[]{{"name",Type::stem}};
constexpr Argument nameField[]{{"name",Type::text}};
constexpr Argument observation[]{{"observation",Type::text}};
constexpr Argument answer[]{{"observation",Type::text},{"index",Type::index}};
constexpr Argument pick[]{{"observation",Type::text},{"index",Type::row}};
constexpr Argument slider[]{{"observation",Type::text},{"index",Type::row},{"value",Type::numeric}};
constexpr Argument surface[]{{"name",Type::text},{"path",Type::path,false}};
constexpr Argument choose[]{{"name",Type::text},{"path",Type::path,false},{"observation",Type::text},
                            {"index",Type::row},{"activate",Type::flag,false}};
constexpr Argument leave[]{{"name",Type::text},{"observation",Type::text}};
constexpr Argument toggle[]{{"open",Type::flag},{"expected",Type::flag}};
constexpr Description entries[] {
    {Action::scene,"inspect.scene","Current player, world, readiness and cell",{}},
    {Action::pose,"object.pose","Reference position, orientation in radians, scale, cell and world",pose},
    {Action::node,"model.node","A loaded node's local and world transforms",node},
    {Action::menu,"ui.menu","Observed menu visibility and pause state",menu},
    {Action::count,"inventory.count","Number of copies of an item held by the player",item},
    {Action::add,"inventory.add","Add a bounded quantity in an owned test session and remeasure",add,true},
    {Action::mainMenu,"menu.inspect","Read the current main-menu state and available entries",{}},
    {Action::selectNew,"menu.selectNew","Select the enabled New Game entry and request confirmation",{},true},
    {Action::confirmNew,"menu.confirmNew","Accept only an observed New Game confirmation",{},true},
    {Action::selectQuit,"menu.selectQuit","Select the enabled desktop quit entry",{},true},
    {Action::confirmQuit,"menu.confirmQuit","Accept only a desktop quit confirmation",{},true},
    {Action::listSaves,"menu.saves","List visible saves newest first with size and modification time",{}},
    {Action::openLoad,"menu.openLoad","Open the main menu Load list",{},true},
    {Action::showAll,"menu.showAllSaves","Select Show All Saves from the open character filter",{},true},
    {Action::selectLoad,"menu.selectLoad","Choose a named save in the visible main menu list",load,true},
    {Action::loadSave,"menu.load","Confirm the named save in the load prompt or request it from the world",load,true},
    {Action::selectContinue,"menu.selectContinue","Select Continue only for the unique newest observed save",load,true},
    {Action::resumeLatest,"menu.continue","Confirm Continue at the main menu or load the newest save in play",load,true},
    {Action::toMenu,"menu.return","Ask the current playable world to return to the main menu",{},true},
    {Action::intro,"intro.inspect","Start provider, quest state, editor and gameplay controls",{}},
    {Action::skipIntro,"intro.skip","Confirm New Game using the built-in vanilla quick start",{},true},
    {Action::resetIntro,"intro.restore","Restore the test quick-start selector after reaching the editor",{},true},
    {Action::character,"character.inspect","Read player identity, appearance and editor state",{}},
    {Action::editorControls,"character.controls","Read the editor's races, supported slider ranges, values and steps",{}},
    {Action::race,"character.race","Select an observed editor race by its row",pick,true},
    {Action::slider,"character.slider","Set an observed sex, preset or appearance slider",slider,true},
    {Action::finishEditor,"character.finish","Open the current editor's finish confirmation",{},true},
    {Action::showName,"character.showName","Open the naming field after the editor confirmation",{},true},
    {Action::nameEditor,"character.name","Set and submit the name at the verified naming step",nameField,true},
    {Action::dialog,"ui.dialog","Read the current message box with observed origin evidence",{}},
    {Action::answer,"ui.answer","Choose a button on the same observed message box",answer,true},
    {Action::surface,"ui.inspect","Read a bounded UI node in an open menu",surface},
    {Action::list,"ui.list","Inspect dialogue, inventory, mcm.mods, mcm.pages, mcm.options or a named movie list",surface},
    {Action::choose,"ui.choose","Select an observed list entry and optionally activate a supported choice",choose,true},
    {Action::leaveDialogue,"dialogue.leave","Request exit from the same observed conversation",leave,true},
    {Action::journal,"ui.journal","Open or close the journal from its observed state",toggle,true},
    {Action::mcm,"ui.mcm","Open or close the SkyUI configuration panel inside the journal",toggle,true},
    {Action::notifications,"ui.notifications","Sample HUD messages and the history of observed occurrences in this world",{}},
    {Action::framework,"ui.framework","Inspect the optional native menu framework",{}},
    {Action::frameworkToggle,"ui.frameworkOpen","Set the framework window if its observed state matches",toggle,true},
    {Action::dismissTutorial,"ui.dismissTutorial","Dismiss only the same observed foreground tutorial",observation,true},
    {Action::snapshot,"ui.snapshot","Open menu names in stack order, pause and modal state",{}},
};

Json fields(const Description& action) {
    Json props = Json::object(), required = Json::array();
    for (const auto& p : action.arguments) {
        if (p.required) required.push_back(p.name);
        switch (p.type) {
        case Type::text: props[p.name] = {{"type","string"},{"minLength",1},{"maxLength",128},{"maxBytes",128}}; break;
        case Type::row: props[p.name] = {{"type","integer"},{"minimum",0},{"maximum",4095},{"unit","zero-based"}}; break;
        case Type::numeric: props[p.name] = {{"type","number"},{"unit","editor-native"}}; break;
        case Type::index: props[p.name] = {{"type","integer"},{"minimum",0},{"maximum",255},{"unit","zero-based"}}; break;
        case Type::stem: props[p.name] = {{"type","string"},{"minLength",1},{"maxLength",255},{"maxBytes",255},{"pattern",R"(^[^\\/:*?"<>|\x00-\x1f\x7f]+$)"}}; break;
        case Type::path: props[p.name] = {{"type","string"},{"minLength",1},{"maxLength",512},{"maxBytes",512}}; break;
        case Type::flag: props[p.name] = {{"type","boolean"}}; break;
        case Type::quantity: props[p.name] = {{"type","integer"},{"minimum",1},{"maximum",100},{"unit","items"}}; break;
        }
    }
    return {{"type","object"},{"additionalProperties",false},{"properties",props},{"required",required}};
}
}  // namespace

std::span<const Description> actions() { return entries; }

const Description& describe(std::string_view name) {
    for (const auto& d : entries) if (name == d.name) return d;
    throw std::invalid_argument("unknownAction");
}

const Description& describe(Action id) {
    for (const auto& d : entries) if (id==d.id) return d;
    throw std::invalid_argument("unknownAction");
}

void validate(const Description& d, const Json& args) {
    if (!args.is_object()) throw std::invalid_argument("invalidArguments");
    std::size_t seen = 0;
    for (const auto& p : d.arguments) {
        if (!args.contains(p.name)) {
            if (p.required) throw std::invalid_argument("missingArgument:" + std::string(p.name));
            continue;
        }
        ++seen;
        const auto& value = args.at(p.name);
        bool good = false;
        switch (p.type) {
        case Type::row: good = value.is_number_integer() && value>=0 && value<=4095; break;
        case Type::numeric: good = value.is_number() && std::isfinite(value.get<double>()); break;
        case Type::index: good = value.is_number_integer() && value>=0 && value<=255; break;
        case Type::stem:
        case Type::path:
        case Type::text:
            if (value.is_string()) {
                const auto& s = value.get_ref<const std::string&>();
                good = !s.empty() && s.size() <= (p.type==Type::stem?255u:p.type==Type::path?512u:128u) &&
                    std::none_of(s.begin(),s.end(),[](unsigned char c){ return c < 32 || c == 127; });
                if (good && p.type==Type::stem)
                    good=s.find_first_of("\\/:*?\"<>|")==s.npos && s.back()!='.' && s.back()!=' ';
            }
            break;
        case Type::flag: good = value.is_boolean(); break;
        case Type::quantity: good = value.is_number_integer() && value >= 1 && value <= 100; break;
        }
        if (!good) throw std::invalid_argument("invalidArgument:" + std::string(p.name));
    }
    if (seen != args.size()) throw std::invalid_argument("unknownArgument");
}

Json resultSchema(Action action, std::string_view distanceUnit) {
    Json props=Json::object();
    const auto vector=[&](std::size_t n,std::string_view unit) {
        return Json{{"type","array"},{"items",{{"type","number"}}},{"minItems",n},{"maxItems",n},{"unit",unit}};
    };
    const auto shape=[](Json fields) {
        Json required=Json::array();
        for(const auto& [name,type]:fields.items()) required.push_back(name);
        return Json{{"type","object"},{"properties",std::move(fields)},{"required",std::move(required)}};
    };
    const Json count{{"type","integer"},{"minimum",0},{"maximum",INT32_MAX},{"unit","items"}};
    const Json flag{{"type","boolean"}};
    const Json word{{"type","string"},{"minLength",1},{"maxLength",512}};
    switch(action) {
    case Action::listSaves:
        props["saves"]={{"type","array"},{"minItems",0},{"maxItems",256},
            {"items",shape({{"name",word},{"bytes",word},{"modified",word}})}};
        props["truncated"]=flag;
        break;
    case Action::intro:
        props["provider"]=word;
        props["stage"]=count;
        props["movement"]=props["looking"]=props["creator"]=props["completed"]=flag;
        break;
    case Action::editorControls:
        props["observation"]=props["editor"]=word;
        props["races"]={{"type","array"},{"minItems",0},{"maxItems",4096},
            {"items",shape({{"index",count},{"label",word},{"available",flag}})}};
        props["sliders"]={{"type","array"},{"minItems",0},{"maxItems",4096},
            {"items",shape({{"index",count},{"label",word},{"kind",word},{"available",flag}})}};
        break;
    case Action::character:
        props["race"]=word;
        props["editor"]=word;
        props["sex"]={{"type","integer"},{"minimum",0},{"maximum",1}};
        props["weight"]={{"type","number"},{"unit","percent"}};
        props["open"]=flag;
        break;
    case Action::dialog:
        props["open"]=flag;
        break;
    case Action::list:
        props["name"]=props["menu"]=props["path"]=props["observation"]=word;
        props["canActivate"]=props["canSelect"]=flag;
        props["entries"]={{"type","array"},{"minItems",0},{"maxItems",1024},
            {"items",shape({{"index",count},{"enabled",flag}})}};
        break;
    case Action::notifications: {
        const Json message{{"type","string"},{"minLength",1},{"maxLength",4096}};
        props["shown"]={{"type","array"},{"minItems",0},{"maxItems",64},{"items",message}};
        props["history"]={{"type","array"},{"minItems",0},{"maxItems",64},
            {"items",shape({{"id",word},{"text",message},{"observedNs",{{"type","integer"},{"minimum",0},{"maximum",INT64_MAX}}}})}};
        props["sampled"]=props["evicted"]=flag;
        props["queued"]=count;
        break;
    }
    case Action::surface:
        props["name"]=props["path"]=props["kind"]=word;
        props["truncated"]=flag;
        break;
    case Action::framework:
    case Action::frameworkToggle:
        props["open"]=flag;
        props["apiVersion"]=count;
        break;
    case Action::resetIntro:
        props["restored"]=flag;
        break;
    case Action::selectLoad:
    case Action::loadSave:
    case Action::selectContinue:
    case Action::resumeLatest:
        props["name"]=word;
        props["dispatched"]=flag;
        break;
    case Action::choose:
        props["entry"]=shape({{"index",count},{"enabled",flag}});
        props["selectionVerified"]=props["activationRequested"]=props["dispatched"]=flag;
        break;
    case Action::skipIntro:
    case Action::selectQuit:
    case Action::confirmQuit:
    case Action::toMenu:
    case Action::leaveDialogue:
    case Action::dismissTutorial:
    case Action::journal:
    case Action::mcm:
    case Action::race:
    case Action::slider:
    case Action::finishEditor:
    case Action::showName:
    case Action::nameEditor:
    case Action::answer:
        props["dispatched"]=flag;
        break;
    case Action::scene: props["ready"]={{"type","boolean"}};break;
    case Action::mainMenu: {
        Json text{{"type","string"},{"minLength",1},{"maxLength",256}};
        auto entry=shape({{"text",text},{"disabled",{{"type","boolean"}}},{"index",count}});
        props["state"]=text;
        props["entries"]={{"type","array"},{"minItems",1},{"maxItems",32},{"items",entry}};
        props["newSelected"]=props["quitSelected"]=props["continueSelected"]=flag;
        break;
    }
    case Action::showAll:
    case Action::openLoad:
    case Action::selectNew:
    case Action::confirmNew:
        props["dispatched"]={{"type","boolean"}};
        break;
    case Action::snapshot:
        props["menus"]={{"type","array"},{"minItems",0},{"maxItems",128},{"items",{{"type","string"},{"minLength",1},{"maxLength",256}}}};
        props["layers"]={{"type","array"},{"minItems",0},{"maxItems",128},
            {"items",shape({{"index",count},{"modal",flag},{"movie",flag}})}};
        props["complete"]=props["modal"]=props["paused"]=flag;
        break;
    case Action::menu:
        props["open"]={{"type","boolean"}};
        props["paused"]={{"type","boolean"}};
        break;
    case Action::pose:
        props["position"]=vector(3,distanceUnit);
        props["anglesRadians"]=vector(3,"radians");
        props["scale"]={{"type","number"},{"unit","ratio"}};
        break;
    case Action::node: {
        const auto transform=shape({{"translation",vector(3,distanceUnit)},
            {"rotationRowMajor",vector(9,"unitless")},{"scale",{{"type","number"},{"unit","ratio"}}}});
        props["worldTransform"]=transform;
        props["localTransform"]=transform;
        break;
    }
    case Action::add:
        props["before"]=count;
        props["added"]=count;
        [[fallthrough]];
    case Action::count: props["count"]=count;break;
    }
    return shape(std::move(props));
}

namespace {
bool conforms(const Json& j,const Json& definition) {
    const auto& type=definition.at("type");
    if(type=="object") {
        if(!j.is_object()) return false;
        for(const auto& [key,property]:definition.at("properties").items())
            if(!j.contains(key) || !conforms(j.at(key),property)) return false;
        return true;
    }
    if(type=="array") {
        if(!j.is_array() || j.size()<definition.at("minItems").get<std::size_t>() || j.size()>definition.at("maxItems").get<std::size_t>()) return false;
        for(const auto& element:j) if(!conforms(element,definition.at("items"))) return false;
        return true;
    }
    if(type=="string") return j.is_string() && !j.get_ref<const std::string&>().empty() &&
        j.get_ref<const std::string&>().size()<=definition.at("maxLength").get<std::size_t>();
    if(type=="boolean") return j.is_boolean();
    if(type=="number") return j.is_number();
    if(type=="integer") return j.is_number_integer() && j>=definition.at("minimum") && j<=definition.at("maximum");
    return false;
}
} // namespace

bool resultMatches(Action action,const Json& args,const Json& value) {
    if(!conforms(value,resultSchema(action,""))) return false;
    if (action==Action::snapshot) {
        std::size_t known=0,position=0;
        const auto& menus=value.at("menus");
        for (const auto& layer:value.at("layers")) {
            if (layer.at("index")!=position++ || !layer.contains("name")) return false;
            if (layer.at("name").is_null()) {
                if (!layer.contains("reason") || !layer.at("reason").is_string() || layer.at("reason").empty()) return false;
            } else if (known>=menus.size() || layer.at("name")!=menus.at(known++)) return false;
        }
        return known==menus.size() && value.at("complete")==(position==known);
    }
    if (action==Action::dialog && value.at("open")==true) {
        if (!value.contains("body") || !value.at("body").is_string() || !value.contains("buttons") ||
            !value.at("buttons").is_array() || value.at("buttons").empty() || value.at("buttons").size()>256 ||
            !value.contains("observation") || !value.at("observation").is_string() || value.at("observation").empty()) return false;
        for (const auto& label:value.at("buttons")) if (!label.is_string()) return false;
    }
    if (action==Action::selectLoad || action==Action::loadSave || action==Action::selectContinue || action==Action::resumeLatest)
        return value.at("dispatched")==true && value.at("name")==args.at("name");
    if (action==Action::choose) return value.at("dispatched")==true && value.at("selectionVerified")==true &&
        value.at("entry").at("enabled")==true && value.at("entry").at("index")==args.at("index") &&
        value.at("activationRequested")==args.value("activate",false);
    if (action==Action::resetIntro) return value.at("restored")==true;
    if (action==Action::frameworkToggle) return value.at("open")==args.at("open");
    if (action==Action::character) return value.at("weight")>=0 && value.at("weight")<=100;
    if (value.contains("dispatched") && describe(action).modifies) return value.at("dispatched")==true;
    if(action!=Action::add) return true;
    return value.at("added")==args.at("quantity") &&
           value.at("count").get<std::int64_t>()-value.at("before").get<std::int64_t>()==
           args.at("quantity").get<int>();
}

Json schema() {
    Json alternatives = Json::array();
    for (const auto& d : actions()) {
        alternatives.push_back({{"type","object"},{"description",d.summary},{"additionalProperties",false},
            {"required",{"action","args"}},{"properties",{
                {"action",{{"type","string"},{"const",d.name}}},
                {"args",fields(d)}, {"expect",{{"type","object"},{"minProperties",1}}}
            }}});
    }
    const Json identifier{{"type","string"},{"minLength",1},{"maxLength",128},{"pattern","^[a-zA-Z0-9_.-]+$"}};
    Json cases=Json::array();
    for (std::string_view op:{"catalog","receipt","script","agent"}) {
        Json mode{{"properties",{{"operation",{{"const",op}}}}}};
        if (op=="catalog") {
            mode["maxProperties"]=2;
        } else if (op=="receipt") {
            mode["required"]={"session","run","id"};
            for (auto name:{"steps","generation","timeoutMs"}) mode["properties"][name]=false;
        } else {
            mode["required"]={"session","generation","run","id","steps"};
            if (op=="agent") mode["properties"]["steps"]={{"maxItems",1}};
        }
        cases.push_back(std::move(mode));
    }
    return {{"type","object"},{"required",{"protocol","operation"}},{"additionalProperties",false},
        {"oneOf",std::move(cases)},{"maxBytes",maxInput},
        {"properties",{
            {"protocol",{{"type","string"},{"const",protocol}}},
            {"operation",{{"type","string"},{"enum",{"catalog","script","agent","receipt"}}}},
            {"session",identifier},{"generation",{{"type","integer"},{"minimum",0},{"maximum",UINT64_MAX}}},
            {"run",identifier},{"id",identifier},
            {"timeoutMs",{{"type","integer"},{"minimum",10},{"maximum",30000}}},
            {"detail",{{"type","string"},{"enum",{"compact","raw"}}}},
            {"steps",{{"type","array"},{"minItems",1},{"maxItems",64},{"items",{{"oneOf",alternatives}}}}}
        }}};
}
}  // namespace autotest
