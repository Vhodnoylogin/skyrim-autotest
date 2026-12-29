#include "WorldRuntime.h"
#include <format>

namespace observer::world {
json Vec(const RE::NiPoint3& v) { return json::array({v.x,v.y,v.z}); }
json Transform(const RE::NiTransform& t) {
    auto matrix = json::array();
    for (const auto& row : t.rotate.entry) for (float v : row) matrix.push_back(v);
    return {{"translation",Vec(t.translate)},{"rotationRowMajor",matrix},{"scale",t.scale}};
}
std::string Hex(std::uint32_t id) { return std::format("0x{:08X}",id); }
RE::TESObjectREFR* Ref(std::uint32_t id) {
    const auto form = RE::TESForm::LookupByID(id);
    return form ? form->As<RE::TESObjectREFR>() : nullptr;
}
json Identity(RE::TESObjectREFR* ref, std::uint64_t gen) {
    json out{{"form",Hex(ref->GetFormID())},{"loadGeneration",gen},
             {"runtimeHandle",ref->GetHandle().native_handle()}};
    const auto file = ref->GetFile(0);
    if (!ref->IsDynamicForm() && file) {
        out["sourcePlugin"] = file->fileName;
        out["localFormId"] = Hex(ref->GetLocalFormID());
    }
    return out;
}

namespace {
json ReadRef(std::uint32_t id, std::uint64_t gen,const Query& request) {
    const auto ref = Ref(id);
    if (!ref) return {{"form",Hex(id)},{"status","unavailable"},{"reason","Reference not resolved"}};
    json out{{"identity",Identity(ref,gen)},{"status","available"},{"deleted",ref->IsDeleted()},
             {"disabled",ref->IsDisabled()},{"position",Vec(ref->GetPosition())},{"anglesRadians",Vec(ref->GetAngle())},
             {"scale",ref->GetScale()}};
    const auto base = ref->GetBaseObject();
    out["baseForm"] = base ? json(Hex(base->GetFormID())) : json(nullptr);
    const auto cell = ref->GetParentCell();
    out["cellForm"] = cell ? json(Hex(cell->GetFormID())) : json(nullptr);
    const auto root = ReadRoot(ref, false, gen, out);
    out["loaded3D"] = root != nullptr;
    out["sceneTransform"] = root ? Transform(root->world) : json(nullptr);
    ReadActorFields(ref, request, out);
    if (!observer::Finite(out)) return {{"form",Hex(id)},{"status","unavailable"},{"reason","Non-finite reference transform"}};
    return out;
}

json ReadNode(const observer::NodeRequest& request, std::uint64_t gen) {
    json out{{"form",Hex(request.ref)},{"name",request.name},{"firstPerson",request.firstPerson}};
    const auto ref = Ref(request.ref);
    if (!ref || ref->IsDeleted()) { out.update({{"status","unavailable"},{"reason","Reference missing or deleted"}}); return out; }
    out["identity"] = Identity(ref,gen);
    const auto root = ReadRoot(ref, request.firstPerson, gen, out);
    if (!root) { out.update({{"status","unavailable"},{"reason","Requested 3D tree not loaded"}}); return out; }
    const auto node = root->GetObjectByName(RE::BSFixedString(request.name));
    if (!node) { out.update({{"status","unavailable"},{"reason","Node not found"}}); return out; }
    out.update({{"status","available"},{"world",Transform(node->world)},{"local",Transform(node->local)},
        {"worldBound",{{"center",Vec(node->worldBound.center)},{"radius",node->worldBound.radius}}},
        {"sceneCollisionObjectPresent",node->GetCollisionObject()!=nullptr}});
    if (!observer::Finite(out)) return {{"form",Hex(request.ref)},{"name",request.name},{"status","unavailable"},{"reason","Non-finite node transform"}};
    return out;
}
}

json Snapshot(const Query& request, std::uint64_t gen, std::int64_t deadline) {
    static std::uint64_t sample = 0;  // SKSE main thread only
    const auto started = Now();
    json out{{"schemaVersion",1},{"observerVersion",Version},{"ok",true},
        {"sessionId",session},{"loadGeneration",gen},{"sampleId",++sample},
        {"producerFrame",Frame()},{"producerMonotonicNs",started},
        {"phase","skse_main_thread_task"},{"units","skyrim_engine_units"},{"space","world"},
        {"coherence",{{"mode","single_main_thread_task"},{"physics","not_sampled"},{"render","not_synchronized"}}},
        {"refs",json::array()},{"nodes",json::array()},
        {"physics",{{"status","unavailable"},{"reason","No safe phase collector"}}},
        {"render",{{"status","unavailable"},{"reason","No renderer provider"}}}};
    bool complete = true;
    auto& refs = out["refs"].get_ref<json::array_t&>();
    auto& nodes = out["nodes"].get_ref<json::array_t&>();
    refs.reserve(request.refs.size());
    nodes.reserve(request.nodes.size());
    for (const auto id : request.refs) {
        const auto& row = refs.emplace_back(ReadRef(id, gen, request));
        complete &= row.at("status") == "available";
        if (row.contains("actor"))
            complete &= row.at("actor").at("status") == "available";
    }
    for (const auto& node : request.nodes) {
        const auto& row = nodes.emplace_back(ReadNode(node, gen));
        complete &= row.at("status") == "available";
    }
    complete &= ReadDomains(request, gen, deadline, out);
    out["quality"] = complete ? "complete" : "partial";
    out["durationUs"] = (Now() - started) / 1000;
    return out;
}
}
