// Read-only Skyrim VR observer. Requires the published HIGGS 001 interface, no consumer API.
#include "AutotestPlugin.h"
#include "Events.h"
#include "higgsinterface001.h"

namespace {
using namespace autotest::plugin;
using namespace higgs_observation;
using Interface = HiggsPluginAPI::IHiggsInterface001;
Recorder history;
Interface* hands{};
bool containerEvents{};

Identity identify(RE::TESObjectREFR* ref)
{
    if (!ref) return {};
    auto* base=ref->GetBaseObject();
    return {ref->GetFormID(),ref->GetHandle().native_handle(),base ? base->GetFormID() : 0};
}
Json identity(const Identity& id)
{
    return {{"refFormId",id.ref ? Json(id.ref) : Json(nullptr)},
            {"handle",id.handle ? Json(id.handle) : Json(nullptr)},
            {"baseFormId",id.base ? Json(id.base) : Json(nullptr)}};
}

template<Kind kind>
void recordHand(bool left, ::TESObjectREFR* raw) noexcept
{
    const auto epoch=history.epoch();
    if (!epoch) return;
    Event e{kind,Frame(),MonotonicNs()};
    e.left=left;
    e.object=identify(reinterpret_cast<RE::TESObjectREFR*>(raw));
    history.record(epoch,e);
}

struct Transfers final : RE::BSTEventSink<RE::TESContainerChangedEvent> {
    RE::BSEventNotifyControl ProcessEvent(const RE::TESContainerChangedEvent* change,
        RE::BSTEventSource<RE::TESContainerChangedEvent>*) override
    {
        const auto epoch=history.epoch();
        if (epoch && change && (change->oldContainer==0x14 || change->newContainer==0x14)) {
            Event e{Kind::containerChanged,Frame(),MonotonicNs()};
            e.from=change->oldContainer;
            e.to=change->newContainer;
            e.count=change->itemCount;
            e.unique=change->uniqueID;
            e.object.base=change->baseObj;
            // A stack-only inventory event is not evidence about a particular world reference.
            if (auto ref=change->reference.get()) {
                const auto candidate=identify(ref.get());
                if (candidate.exact() && candidate.base==change->baseObj &&
                    candidate.handle==change->reference.native_handle()) e.object=candidate;
            }
            history.record(epoch,e);
        }
        return RE::BSEventNotifyControl::kContinue;
    }
} transfers;

Json events(const History& h, Tick after)
{
    Json rows=Json::array();
    for (auto seq=(std::max)(h.oldest(),after)+1;seq<=h.last;++seq) {
        const auto& e=h.at(seq);
        const bool container=e.kind==Kind::containerChanged;
        auto row=identity(e.object);
        row.update({{"seq",seq},{"lifecycleEpoch",h.epoch},{"producerFrame",e.frame},
                    {"producerMonotonicNs",e.ns},{"identityKnown",e.object.exact()},
                    {"physicalHand",container ? Json(nullptr) : Json(e.left ? "left" : "right")},
                    {"kind",container ? "containerChanged" : e.kind==Kind::grabbed ? "grabbed" : "dropped"}});
        if (container) row.update({{"oldContainer",e.from},{"newContainer",e.to},{"itemCount",e.count},{"uniqueId",e.unique}});
        rows.push_back(std::move(row));
    }
    return rows;
}

bool sampleHand(Json& result, bool left)
{
    auto* raw=hands->GetGrabbedObject(left);
    const bool holding=hands->IsHoldingObject(left);
    const auto id=identify(reinterpret_cast<RE::TESObjectREFR*>(raw));
    result={{"holding",holding},{"identityKnown",id.exact()},{"held",raw ? identity(id) : Json(nullptr)}};
    return holding ? id.exact() : raw==nullptr;
}

void inventory(Json& out, RE::Actor& player, Id base)
{
    const auto form=[](RE::TESForm* f) { return f ? f->GetFormID() : 0; };
    out["equippedLeft"]=form(player.GetEquippedObject(true));
    out["equippedRight"]=form(player.GetEquippedObject(false));
    out["countByBase"]=Json::object();
    out["count"]=nullptr;
    out["inventoryStatus"]=base ? "base_unavailable" : "not_requested";
    if (!base) return;
    auto* item=RE::TESForm::LookupByID(base);
    if (!item || !item->IsBoundObject() || item->IsDeleted()) return;
    auto items=player.GetInventoryCounts([item](RE::TESBoundObject& entry) {return &entry==item;});
    const auto count=items.empty() ? 0 : items.begin()->second;
    if (count<0 || items.size()>1) { out["inventoryStatus"]="ambiguous_count"; return; }
    out["inventoryStatus"]="available";
    out["countByBase"][std::to_string(base)]=count;
    out["count"]=count;
}

struct Observer {
    static void Reset() { history.arm(0); }
    static void OnMessage(const Message& m)
    {
        if (m.type!=SKSE::MessagingInterface::kDataLoaded) return;
        // 001 has no unregister. Never attach twice, even if a callback registration failed.
        static bool attempted{};
        if (std::exchange(attempted,true)) return;
        struct Request { void* (*get)(unsigned){}; } request;
        const auto* bus=SKSE::GetMessagingInterface();
        if (!bus || !bus->Dispatch(0xF9279A57,&request,sizeof(request),"HIGGS") || !request.get) return;
        auto* api=static_cast<Interface*>(request.get(1));
        if (!api) return;
        try {
            api->AddGrabbedCallback(recordHand<Kind::grabbed>);
            api->AddDroppedCallback(recordHand<Kind::dropped>);
            if (auto* source=RE::ScriptEventSourceHolder::GetSingleton()) {
                source->AddEventSink<RE::TESContainerChangedEvent>(&transfers);
                containerEvents=true;
            }
            hands=api;
        } catch (...) { hands=nullptr; }
    }
    static const char* Read(Json& out, const ActorView& view, const Json& selection)
    {
        if (view.actor.GetFormID()!=0x14) return "player_required";
        if (!hands) return "higgs_001_unavailable";
        const auto option=[&](const char* key) -> Id {
            return selection.is_object() ? selection.value(key,Id{}) : 0;
        };
        auto& data=out["higgs"]=Json::object();
        const auto after=option("afterSeq");
        const auto begin=Frame();
        const auto startSeq=history.arm(view.epoch);
        const bool left=sampleHand(data["left"],true);
        const bool right=sampleHand(data["right"],false);
        inventory(data,view.actor,option("baseFormId"));
        if (auto id=option("refFormId")) {
            auto* ref=RE::TESForm::LookupByID<RE::TESObjectREFR>(id);
            auto& world=data["world"]=identity(identify(ref));
            world["requested"]=id;
            world["status"]=ref ? "resolved" : "not_resolved";
            if (ref) world.update({{"loaded",ref->Is3DLoaded()},{"disabled",ref->IsDisabled()},{"deleted",ref->IsDeleted()}});
        }
        const auto h=history.snapshot();
        if (h.epoch!=view.epoch) return "higgs_world_changed";
        const bool coherent=begin && begin==Frame() && h.last==startSeq && left && right;
        const bool covered=after>=h.oldest() && after<=h.last;
        data.update({{"status",coherent ? "available" : "sample_changed_or_identity_unavailable"},
                     {"build",hands->GetBuildNumber()},{"containerEvents",containerEvents},
                     {"coherent",coherent},{"lastSeq",h.last},{"overflow",h.oldest()},
                     {"invalidEvents",h.invalid},{"cursorCovered",covered},{"complete",covered && !h.invalid && coherent},
                     {"events",events(h,after)}});
        return nullptr;
    }
};
}
AUTOTEST_PLUGIN(Observer)
