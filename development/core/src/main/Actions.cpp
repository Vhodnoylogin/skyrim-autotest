#include "autotest/Execution.h"
#include <algorithm>
#include <array>
#include <stdexcept>

namespace autotest {
namespace {
using Type = ArgumentType;
constexpr Argument pose[]{{"ref",Type::text}};
constexpr Argument node[]{{"ref",Type::text},{"name",Type::text},{"firstPerson",Type::flag,false}};
constexpr Argument menu[]{{"name",Type::text}};
constexpr Argument item[]{{"item",Type::text}};
constexpr Argument add[]{{"item",Type::text},{"quantity",Type::quantity}};
constexpr Description entries[] {
    {Action::scene,"inspect.scene","Current player, world, readiness and cell",{}},
    {Action::pose,"object.pose","Reference position, orientation in radians, scale, cell and world",pose},
    {Action::node,"model.node","A loaded node's local and world transforms",node},
    {Action::menu,"ui.menu","Observed menu visibility and pause state",menu},
    {Action::count,"inventory.count","Number of copies of an item held by the player",item},
    {Action::add,"inventory.add","Add a bounded quantity in an owned test session and remeasure",add,true},
};

Json fields(const Description& action) {
    Json props = Json::object(), required = Json::array();
    for (const auto& p : action.arguments) {
        if (p.required) required.push_back(p.name);
        switch (p.type) {
        case Type::text: props[p.name] = {{"type","string"},{"minLength",1},{"maxLength",128},{"maxBytes",128}}; break;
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
        case Type::text:
            if (value.is_string()) {
                const auto& s = value.get_ref<const std::string&>();
                good = !s.empty() && s.size() <= 128 &&
                    std::none_of(s.begin(),s.end(),[](unsigned char c){ return c < 32 || c == 127; });
            }
            break;
        case Type::flag: good = value.is_boolean(); break;
        case Type::quantity: good = value.is_number_integer() && value >= 1 && value <= 100; break;
        }
        if (!good) throw std::invalid_argument("invalidArgument:" + std::string(p.name));
    }
    if (seen != args.size()) throw std::invalid_argument("unknownArgument");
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
    return {{"type","object"},{"required",{"protocol","operation"}},{"additionalProperties",false},
        {"properties",{
            {"protocol",{{"type","string"},{"const",protocol}}},
            {"operation",{{"type","string"},{"enum",{"catalog","script","agent","receipt"}}}},
            {"session",{{"type","string"}}},{"generation",{{"type","integer"},{"minimum",0}}},
            {"run",{{"type","string"}}},{"id",{{"type","string"}}},
            {"timeoutMs",{{"type","integer"},{"minimum",10},{"maximum",30000}}},
            {"detail",{{"type","string"},{"enum",{"compact","raw"}}}},
            {"steps",{{"type","array"},{"minItems",1},{"maxItems",64},{"items",{{"oneOf",alternatives}}}}}
        }}};
}
}  // namespace autotest
