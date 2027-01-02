#include "AutotestPlugin.h"
#include <PluginAPI.h>
#include "Snapshot.h"
#include <bcrypt.h>
#include <fstream>
#include <filesystem>
#ifdef AUTOTEST_FSMP_DIAGNOSTIC
#include "DiagnosticPin.h"
#endif

namespace {
using namespace observer;
using Array=btAlignedObjectArray<btCollisionObject*>;

// Adapted from CLAW's exact-image and public SKSE messaging checks.
inline bool digest(HMODULE module,claw::fsmp::ImageDigest& bytes)
{
    std::array<wchar_t,32768> path{};
    const auto count=GetModuleFileNameW(module,path.data(),static_cast<DWORD>(path.size()));
    if (!count || count>=path.size()) return false;
    std::ifstream in(std::filesystem::path(path.data()),std::ios::binary|std::ios::ate);
    const auto size=in.tellg();
    if (!in || size<=0 || size>32*1024*1024) return false;
    std::vector<unsigned char> image(static_cast<std::size_t>(size));
    in.seekg(0);
    if(!in.read(reinterpret_cast<char*>(image.data()),size)) return false;
    BCRYPT_ALG_HANDLE alg{};
    if (BCryptOpenAlgorithmProvider(&alg,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0) return false;
    const auto result=BCryptHash(alg,nullptr,0,image.data(),static_cast<ULONG>(image.size()),
                                 bytes.data(),static_cast<ULONG>(bytes.size()));
    BCryptCloseAlgorithmProvider(alg,0);
    return result>=0;
}

struct Collector : hdt::IPreStepListener,hdt::IPostStepListener {
    Solver solver{};
    std::atomic<const char*> status{"waiting_for_fsmp"};
    std::atomic<std::uint64_t> until{}, missed{}, callbacks{};
    std::uint64_t expectedPost{};
    std::mutex gate;
    // Publish one completed slot by index. A reader copies only on demand.
    std::array<Step,2> buffers{};
    unsigned published{};
    bool pending{};
    std::uint64_t seq{};
    std::array<Slot,8> slots{};

    void accept(const Array& objects,float timeStep,bool pre)
    {
        const auto now=MonotonicNs();
        if (now>=until.load(std::memory_order_relaxed)) return;
        const auto ticket=++callbacks;
        std::unique_lock lock(gate,std::try_to_lock);
        if (!lock) { ++missed; return; }
        if (now>=until || !std::isfinite(timeStep) || timeStep<0) {pending=false;return;}
        auto& staging=buffers[published^1];
        if (pre) {
            if (pending) ++missed;
            staging.before.ns=now;
            staging.before.frame=Frame();
            staging.before.dt=timeStep;
            solver.copy(staging.before,objects,nullptr);
            expectedPost=ticket+1;
            pending=true;
        } else {
            if (!pending || ticket!=expectedPost || staging.before.dt!=timeStep || staging.before.ns>now) {
                pending=false;
                ++missed;
                return;
            }
            pending=false;
            staging.after.ns=now;
            staging.after.frame=Frame();
            staging.after.dt=timeStep;
            staging.linkCount=0;
            solver.copy(staging.after,objects,&staging);
            staging.sequence=++seq;
            published^=1;
        }
    }

    RE::BSEventNotifyControl ProcessEvent(const hdt::PreStepEvent* e,RE::BSTEventSource<hdt::PreStepEvent>*) override
    {
        if (e) accept(e->objects,e->timeStep,true);
        return RE::BSEventNotifyControl::kContinue;
    }
    RE::BSEventNotifyControl ProcessEvent(const hdt::PostStepEvent* e,RE::BSTEventSource<hdt::PostStepEvent>*) override
    {
        if (e) accept(e->objects,e->timeStep,false);
        return RE::BSEventNotifyControl::kContinue;
    }

    const char* attach(hdt::PluginInterface* api)
    {
        const auto module=GetModuleHandleW(L"hdtsmp64.dll");
        claw::fsmp::ImageDigest image{};
        if(!module || !digest(module,image)) return "image_unavailable";
        auto layout=claw::fsmp::providerLayout(module,image);
        if (layout && layout->apiMinor==0) solver.layout=*layout;
#ifdef AUTOTEST_FSMP_DIAGNOSTIC
        else if (image==autotestDiagnosticDigest) {
            auto query=reinterpret_cast<fsmp_probe::Query>(GetProcAddress(module,"AutotestContactApi001"));
            const auto* diag=query?query():nullptr;
            if (!diag || diag->version!=fsmp_probe::abi || diag->frameSize!=sizeof(fsmp_probe::Frame) ||
                !diag->owner || !diag->solved) return "diagnostic_abi_mismatch";
            solver.diagnostic=diag;
        }
#endif
        else return "unqualified_image";
        const auto& [v,b]=api->getVersionInfo();
        if (v.major!=2 || v.minor!=0 || v.patch!=0 || b.major!=3 || b.minor!=24 || b.patch!=0)
            return "unsupported_api";
        api->addListener(static_cast<hdt::IPreStepListener*>(this));
        api->addListener(static_cast<hdt::IPostStepListener*>(this));
        return "ready";
    }
} collector;

struct FSMP {
    static void Startup(Message* msg)
    {
        if (!msg || !msg->sender || _stricmp(msg->sender,"hdtSMP64") ||
            msg->type!=hdt::PluginInterface::MSG_STARTUP || msg->dataLen || !msg->data) return;
        static std::atomic<bool> accepted{};
        if (accepted.exchange(true)) return;
        try {collector.status=collector.attach(static_cast<hdt::PluginInterface*>(msg->data));}
        catch(...) {collector.status="registration_error";}
    }
    static void OnMessage(const Message& msg)
    {
        if (msg.type==SKSE::MessagingInterface::kPostLoad &&
            !SKSE::GetMessagingInterface()->RegisterListener("hdtSMP64",Startup))
            collector.status="registration_unavailable";
    }
    static void Reset()
    {
        std::scoped_lock lock(collector.gate);
        collector.until=collector.missed=0;
        collector.buffers[collector.published].sequence=0;
        collector.pending=false;
        collector.slots={};
    }
    static const char* Read(Json& out,const ActorView& view)
    {
        auto& data=out["fsmp"];
        const std::string_view reason=collector.status.load();
        data={{"ready",reason=="ready"},{"status",reason},{"bodyCount",0},{"step",0},{"truncated",false},
              {"contactStatus","unavailable"},{"contacts",nullptr},{"absenceProven",false},
              {"source","hdtSMP64.PreStep/PostStep"},{"units","Skyrim game units, seconds, radians"},
              {"droppedCallbacks",collector.missed.load()}};
        if(reason!="ready") return nullptr;
        const bool diag=collector.solver.diagnostic!=nullptr;
        data["diagnostic"]=diag;
        auto target=view.actor.GetFormID();
        auto first=target==0x14?key(view.actor.Get3D(true)):0;
        Binding binding{target,view.handle,view.cell.GetFormID(),view.epoch,key(&view.root),
                        first!=key(&view.root)?first:0};
        auto sample=std::make_unique_for_overwrite<Step>();
        std::array<Slot,8> slots;
        std::uint64_t now;
        {
            std::scoped_lock lock(collector.gate);
            now=MonotonicNs();
            auto& all=collector.slots;
            auto it=std::ranges::find_if(all,[&](auto& s){return s.subject.form==target;});
            if(it==all.end()) it=std::ranges::min_element(all,{},&Slot::last);
            if(it->subject!=binding || now-it->last>5'000'000'000ULL) *it={binding,now,now};
            it->last=now;
            collector.until=now+5'000'000'000ULL;
            const auto& recent=collector.buffers[collector.published];
            if(!recent.sequence || recent.before.ns<it->start || recent.after.ns>now) {
                data["status"]="armed";
                return nullptr;
            }
            if(now-recent.after.ns>500'000'000ULL) {data["status"]="stale";return nullptr;}
            *sample=recent;
            slots=all;
        }
        Labels labels;
        unsigned matched=0;
        for(const auto& slot:slots) {
            const auto& s=slot.subject;
            if(!s.form || s.cell!=binding.cell || s.epoch!=binding.epoch ||
               slot.start>sample->before.ns || now-slot.last>5'000'000'000ULL) continue;
            Labels local;
            unsigned skeletonMatches=0;
            if (!identify(local,sample->after,s,false,skeletonMatches) ||
                (s.first && !identify(local,sample->after,s,true,skeletonMatches))) {
                if (s.form==target) {data["status"]="binding_changed";return nullptr;}
                continue;
            }
            if (s.form==target) matched=skeletonMatches;
            labels.merge(local);
            if(!local.empty()) {data["status"]="ambiguous_owner";return nullptr;}
        }
        data["skeletonBodyCount"]=matched;
        render(data,*sample,labels,target,diag);
        if (data["status"]=="no_bound_bodies") {
            data["bindingReason"]=matched?"nodes_unmatched":
                sample->after.truncated || sample->after.unresolved?"incomplete_inventory":
                sample->after.count?"skeleton_unmatched":"empty_inventory";
        }
        return nullptr;
    }
};
}
AUTOTEST_PLUGIN(FSMP)
