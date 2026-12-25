#pragma once
// Separate, opt-in developer build. Observe two shader passes for a selected
// mesh only. Bracket GPU activity, never substitute an adjacent simulation frame.
#include "Gpu.h"
#include <mutex>

namespace geometry::pass {
using Pipeline=RE::BSGraphics::Renderer;
using Pass=RE::BSRenderPass;
using Callback=void (*)(RE::BSShader*,Pass*,std::uint32_t);
using Tag=std::uintptr_t;
inline Tag tag(const void* object) { return reinterpret_cast<Tag>(object); }
enum Lane : unsigned { lighting, utility, laneCount };

struct Identity {
    unsigned form,handle,cell;
    std::uint64_t epoch;
    Tag root,mesh,skin,partition,data;
    bool first;
    bool operator==(const Identity&) const = default;

    bool match(RE::BSGeometry& geometry) const
    {
        auto* instance=geometry.GetGeometryRuntimeData().skinInstance.get();
        return mesh==tag(&geometry) && instance && skin==tag(instance) &&
               partition==tag(instance->skinPartition.get()) && data==tag(instance->skinData.get());
    }
};

struct Ticket {
    Identity key{};
    std::uint64_t id{},armedNs{};
    unsigned frame{},bones{};
    bool withHavok=false;

    bool accepts(unsigned current,std::uint64_t now) const
    {
        return id && current && frame && current>=frame && current-frame<=4 &&
               now>=armedNs && now-armedNs<500'000'000;
    }
};

struct Event {
    std::uint64_t id{},startNs{},endNs{};
    unsigned before{},after{},pass{},flags{},target{},depth{},thread{};
    bool vr=false, stereo=false;
    XYZ adjust[2]{},forward[2]{};
    Cache cache;
    Readback gpu;
    Tag context{};
    const char* reason="pending";

    void record(Pass& draw,unsigned renderFlags,bool useVR)
    {
        vr=useVR;
        pass=draw.passEnum;
        flags=renderFlags;
        auto* state=RE::BSGraphics::RendererShadowState::GetSingleton();
        auto stamp=[&](auto& data,unsigned views) {
            for (unsigned i=0;i<views;++i) {
                const auto p=data.posAdjust.getEye(i);
                adjust[i]={p.x,p.y,p.z};
                const auto f=data.cameraData.getEye(i).viewForward;
                forward[i]={f.x,f.y,f.z};
            }
            target=static_cast<unsigned>(data.renderTargets[0]);
            depth=data.depthStencil;
        };
        if (vr) {
            stereo=Pipeline::GetDrawStereo();
            stamp(state->GetVRRuntimeData(),2);
        } else stamp(state->GetRuntimeData(),1);
    }

    Json report(const Ticket& arm, Lane lane)
    {
        const bool bounded=before && before==after && endNs>startNs && startNs>=arm.armedNs;
        const bool matching=bounded && before==arm.frame;
        const bool activity=bounded && gpu.hasWork();
        const bool palette=activity && !cache.raw.empty() && cache.frame==before &&
                           cache.raw==gpu.rows;
        // posAdjust is sampled separately. The shader can still perform
        // transformations after consuming the palette.
        Json out={{"id",arm.id},{"armedFrame",arm.frame},{"armedNs",arm.armedNs},
                  {"source",lane==lighting?"BSLightingShader.SetupGeometry..RestoreGeometry":
                                           "BSUtilityShader.SetupGeometry..RestoreGeometry"},
                  {"clock","steady_clock"},{"startNs",startNs},{"endNs",endNs},
                  {"passEnum",pass},{"renderFlags",flags},{"renderTarget",target},{"depthStencil",depth},
                  {"renderThread",thread},{"frameBefore",before},{"frameAfter",after},
                  {"stereoEnabled",endNs?Json(stereo):Json(nullptr)},
                  {"view",!endNs?"unknown":!vr?"mono":stereo?"stereo":"unknown"},
                  {"stage",lane==lighting?"end_of_lighting_pass":"end_of_utility_pass"},
                  {"status",reason},{"sameFrameAsArm",matching},
                  {"sameFrameHavok",activity && matching && arm.withHavok},
                  {"pipelineActivity",activity},{"paletteMatchesCache",palette},
                  {"postShaderObserved",false},{"visibilityProven",false},{"individualDrawId",nullptr},
                  {"stats",{{"status",gpu.status},{"iaVertices",gpu.stats.IAVertices},
                    {"iaPrimitives",gpu.stats.IAPrimitives},{"vsInvocations",gpu.stats.VSInvocations},
                    {"psInvocations",gpu.stats.PSInvocations},{"gsInvocations",gpu.stats.GSInvocations}}},
                  {"ia",{{"vertexMatch",gpu.vertexMatch},{"indexMatch",gpu.indexMatch},
                    {"stride",gpu.stride},{"vertexOffset",gpu.vertexOffset},{"indexOffset",gpu.indexOffset},
                    {"topology",static_cast<unsigned>(gpu.topology)}}},
                  {"palette",{{"source","VSGetConstantBuffers1"},{"slot",gpu.slot},{"offset16",gpu.offset},
                    {"length16",gpu.length},{"bufferBytes",gpu.byteWidth},{"status",gpu.palette},
                    {"cacheFrame",cache.frame},{"rawFloat12",gpu.rows}}}};
        if (endNs && finite(adjust[0]) && finite(adjust[1])) {
            out["rendererPosAdjust"]=Json::array({adjust[0]});
            if (vr) out["rendererPosAdjust"].push_back(adjust[1]);
        }
        if (endNs && finite(forward[0]) && finite(forward[1])) {
            out["viewForward"]=Json::array({forward[0]});
            if (vr) out["viewForward"].push_back(forward[1]);
        }
        return out;
    }
};

// Only opaque equality tags for game objects, never dereferenced after a callback.
// A ticket lives for exactly one arm-to-read interval. Retain a bounded set for
// interleaved subjects. No locks are held while invoking the original shader.
struct Window {
    Event event;
    unsigned callbacks{},meshMatches{},firstFrame{},lastFrame{};
    bool claimed=false;
};
struct Slot { Ticket arm{}; Window windows[laneCount]{}; };
inline std::array<Slot,4> slots;
inline std::mutex mutex;
inline std::uint64_t nextId=0;
inline std::atomic<unsigned> untilFrame{};
inline std::array<Callback,2> original[laneCount]{};
inline const char* availability="not_loaded";
inline const char* utilityStatus="not_loaded";

struct Work {
    Ticket ticket;
    Lane lane{};
    Tag passTag{};
    ComPtr<Context> context;
    Event event;
};
inline thread_local Work work;

inline Context* immediate()
{
    auto* renderer=Pipeline::GetSingleton();
    if (!renderer) return nullptr;
    auto& data=renderer->GetRuntimeData();
    // The VR renderer keeps a separate global device pointer. Use the pair
    // from RendererData and verify ownership through the context itself.
    if (!data.forwarder || !data.context) return nullptr;
    auto* ctx=reinterpret_cast<Context*>(data.context);
    ComPtr<ID3D11Device> owner;
    ctx->GetDevice(&owner);
    return owner.Get()==reinterpret_cast<ID3D11Device*>(data.forwarder)?ctx:nullptr;
}

inline void begin(Pass* draw,Lane lane)
{
    auto limit=untilFrame.load(std::memory_order_relaxed);
    if (!limit || !draw || !draw->geometry) return;
    const auto frame=Frame();
    if (!frame || frame>limit) {
        if (frame) untilFrame.compare_exchange_strong(limit,0,std::memory_order_relaxed);
        return;
    }
    const auto now=MonotonicNs();
    {
        std::unique_lock lock(mutex,std::try_to_lock);
        if (!lock) return;
        for (auto& slot:slots) {
            auto& w=slot.windows[lane];
            if (w.claimed || !slot.arm.accepts(frame,now)) continue;
            if (!w.callbacks++) w.firstFrame=frame;
            w.lastFrame=frame;
            if (slot.arm.key.mesh!=tag(draw->geometry)) continue;
            ++w.meshMatches;
            if (!slot.arm.key.match(*draw->geometry)) continue;
            w.claimed=true;
            work.ticket=slot.arm;
            work.lane=lane;
            break;
        }
    }
    if (!work.ticket.id) return;
    auto& event=work.event;
    event.id=work.ticket.id;
    event.before=frame;
    event.startNs=now;
    event.thread=GetCurrentThreadId();
    work.passTag=tag(draw);
    work.context=immediate();
    event.context=tag(work.context.Get());
    if (!work.context || !event.gpu.begin(*work.context.Get())) {
        work.context.Reset();
        event.reason="no_immediate_context_or_query";
    }
}

inline void finish(Pass* draw,unsigned flags)
{
    auto& e=work.event;
    const auto& t=work.ticket;
    if (work.context) {
        auto* mesh=draw?draw->geometry:nullptr;
        if (!mesh || tag(draw)!=work.passTag || !t.key.match(*mesh)) {
            work.context->End(e.gpu.query.Get());
            e.reason="pass_changed";
        } else {
            auto* skin=mesh->GetGeometryRuntimeData().skinInstance.get();
            auto* part=skin->skinPartition.get();
            // Restrict attribution to one unambiguous indexed partition.
            const auto* stream=part && part->numPartitions==1 && part->partitions.data() ?
                                part->partitions.data()->buffData:nullptr;
            e.gpu.finish(*work.context.Get(),t.bones,stream?stream->vertexBuffer:nullptr,
                         stream?stream->indexBuffer:nullptr);
            e.cache.copy(*skin,t.bones);
            e.record(*draw,flags,REL::Module::IsVR());
            e.after=Frame();
            e.endNs=MonotonicNs();
            e.reason="pass_observed";
        }
    }
    std::unique_lock lock(mutex,std::try_to_lock);
    if (lock) for (auto& slot:slots) {
        if (slot.arm.id==t.id) { slot.windows[work.lane].event=std::move(e); break; }
    }
}

template<Lane lane>
void setup(RE::BSShader* self, Pass* draw, std::uint32_t flags)
{
    if (work.ticket.id) {
        // A missing or nested restore makes attribution ambiguous. End the
        // old interval before any more work and discard the measurement.
        if (work.context) work.context->End(work.event.gpu.query.Get());
        work={};
    }
    original[lane][0](self,draw,flags);
    try { begin(draw,lane); } catch (...) { work={}; }
}

template<Lane lane>
void restore(RE::BSShader* self, Pass* draw, std::uint32_t flags)
{
    if (work.ticket.id) {
        try {
            if (work.lane==lane) finish(draw,flags);
            else if (work.context) work.context->End(work.event.gpu.query.Get());
        } catch (...) {}
        work={};
    }
    original[lane][1](self,draw,flags);
}

template<Lane lane>
const char* attach(REL::VariantID tableID)
{
    // Slots 06/07 are the two exact CommonLib BSShader virtual signatures.
    // Do not chain or replace another mod's callbacks.
    const auto addr=tableID.address()+6*sizeof(Callback);
    auto& saved=original[lane];
    const auto& module=REL::Module::get();
    const auto code=module.segment(REL::Segment::textx), table=module.segment(REL::Segment::rdata);
    if (addr<table.address() || addr+sizeof(saved)>table.address()+table.size()) return "unqualified_shader";
    std::memcpy(saved.data(),reinterpret_cast<const void*>(addr),sizeof(saved));
    for (auto fn:saved) {
        const auto p=reinterpret_cast<std::uintptr_t>(fn);
        if (p<code.address() || p>=code.address()+code.size()) return "redirected_shader";
    }
    const std::array<Callback,2> handlers{setup<lane>,restore<lane>};
    return REL::safe_write(addr,handlers.data(),sizeof(handlers),saved.data(),sizeof(saved))?
           "enabled":"unqualified_shader";
}

inline void install(const Message& m)
{
    if (m.type!=SKSE::MessagingInterface::kDataLoaded || original[lighting][0]) return;
    availability=attach<lighting>(RE::VTABLE_BSLightingShader[0]);
    utilityStatus=attach<utility>(RE::VTABLE_BSUtilityShader[0]);
}

inline void reset()
{
    std::lock_guard lock(mutex);
    untilFrame.store(0);
    slots={};
}

inline void sample(Json& out,const ActorView& view,RE::NiAVObject& root,RE::BSTriShape& mesh,bool first)
{
    auto& result=out["lighting"];
    result={{"status",availability},{"utilityStatus",utilityStatus},
            {"previous",nullptr},{"previousUtility",nullptr},{"armedId",nullptr}};
    if ((std::string_view(availability)!="enabled" && std::string_view(utilityStatus)!="enabled") ||
        out["window"]["consistent"]!=true ||
        (out["skinStatus"]!="available" &&
         !(out["skinStatus"]=="partial" && out["cacheStatus"]=="available"))) return;
    const auto* skin=mesh.GetGeometryRuntimeData().skinInstance.get();
    if (!skin || !skin->skinPartition) return;
    const Identity key{view.actor.GetFormID(),view.handle,view.cell.GetFormID(),view.epoch,
                       tag(&root),tag(&mesh),tag(skin),tag(skin->skinPartition.get()),tag(skin->skinData.get()),first};
    const auto frame=Frame();
    if (!frame || frame!=out["window"]["frameAfter"] || frame>UINT32_MAX-4) return;
    Slot prior;
    Ticket ticket{key,0,MonotonicNs(),frame,out["boneCount"].get<unsigned>(),out["sameFrameHavok"]==true};
    {
        std::lock_guard lock(mutex);
        auto it=std::ranges::find_if(slots,[&](const Slot& s){return s.arm.key==key;});
        if (it==slots.end()) it=std::ranges::min_element(slots,{},[](const Slot& s){return s.arm.id;});
        if (it->arm.key==key) prior=std::move(*it);
        ticket.id=++nextId;
        *it=Slot{ticket};
        untilFrame.store(frame+4,std::memory_order_relaxed);
    }
    result["armedId"]=ticket.id;
    result["armedFrame"]=frame;
    if (!prior.arm.id) return;
    for (auto lane:{lighting,utility}) {
        if (std::string_view(lane==lighting?availability:utilityStatus)!="enabled") continue;
        auto& w=prior.windows[lane];
        auto& event=w.event;
        if (!event.id) event.reason=w.claimed?"incomplete_callback":"no_matching_pass_in_window";
        if (event.gpu.query) {
            auto* renderer=Pipeline::GetSingleton();
            TryLock lease(renderer?&renderer->GetLock():nullptr);
            if (lease) {
                if (auto* context=immediate();context && event.context==tag(context)) event.gpu.collect(*context);
            }
        }
        auto& row=result[lane==lighting?"previous":"previousUtility"]=event.report(prior.arm,lane);
        row["observedCallbacks"]={{"total",w.callbacks},{"meshMatches",w.meshMatches},
                                  {"firstFrame",w.firstFrame},{"lastFrame",w.lastFrame}};
    }
}
}
