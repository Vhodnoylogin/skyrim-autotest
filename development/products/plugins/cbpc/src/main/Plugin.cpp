#include "AutotestPlugin.h"
#include "Window.h"

namespace {
using namespace autotest::plugin;

struct CBPC : RE::BSTEventSink<SKSE::ModCallbackEvent> {
    static inline std::array<cbpc::Window,8> windows{};
    static inline std::mutex mutex;
    static inline std::atomic<bool> ready{};
    static inline std::atomic<std::uint64_t> contention{};

    RE::BSEventNotifyControl ProcessEvent(const SKSE::ModCallbackEvent* e,
                                        RE::BSTEventSource<SKSE::ModCallbackEvent>*) override
    {
        if (e && e->eventName.c_str()) {
            const std::string_view name(e->eventName.c_str(),e->eventName.length());
            auto it=std::ranges::find(cbpc::names,name);
            if (it!=cbpc::names.end()) {
                const auto ns=MonotonicNs();
                const auto frame=Frame();
                const std::string_view label=e->strArg.c_str() ?
                    std::string_view(e->strArg.c_str(),e->strArg.length()) : std::string_view{};
                std::unique_lock lock(mutex,std::try_to_lock);
                if (!lock) ++contention;
                else for (auto& w:windows)
                    w.record(reinterpret_cast<std::uintptr_t>(e->sender),
                             static_cast<std::uint8_t>(it-cbpc::names.begin()),label,e->numArg,ns,frame);
            }
        }
        return RE::BSEventNotifyControl::kContinue;
    }

    static void OnMessage(const Message& msg)
    {
        if (msg.type==SKSE::MessagingInterface::kDataLoaded && !ready) {
            if (auto* source=SKSE::GetModCallbackEventSource()) {
                static CBPC sink;
                source->AddEventSink(&sink);
                ready=true;
            }
        }
    }
    static void Reset()
    {
        std::scoped_lock lock(mutex);
        for(auto& w:windows) w.actor={};
        contention=0;
    }
    static const char* Read(Json& out,const ActorView& subject)
    {
        const bool loaded=GetModuleHandleW(L"cbp.dll")!=nullptr;
        auto& data=out["cbpc"];
        data={{"source","SKSE.ModCallbackEvent"},{"sinkReady",ready.load()},{"moduleLoaded",loaded},
              {"count",0},{"sequence",0},{"dropped",0},{"events",Json::array()},
              {"status","unavailable"},{"absenceProven",false},{"solverStep",nullptr},
              {"contactStatus","unavailable"},{"frameSource","SKSE callback delivery"},
              {"activeShapes",nullptr},{"solverParameters",nullptr},{"signedContacts",nullptr}};
        if (!loaded || !ready) return nullptr;
        cbpc::Identity key{subject.actor.GetFormID(),subject.handle,subject.cell.GetFormID(),subject.epoch,
            reinterpret_cast<std::uintptr_t>(static_cast<RE::TESForm*>(&subject.actor)),
            reinterpret_cast<std::uintptr_t>(&subject.root)};
        cbpc::Window snapshot;
        bool fresh;
        std::uint64_t missed;
        {
            std::scoped_lock lock(mutex);
            auto it=std::ranges::find_if(windows,[&](auto& w){return w.actor.form==key.form;});
            if (it==windows.end()) it=std::ranges::min_element(windows,{},&cbpc::Window::last);
            const auto now=MonotonicNs();
            fresh=it->bind(key,now);
            snapshot=*it;
            missed=contention.load();
        }
        auto& rows=data["events"];
        const auto size=std::min<std::uint64_t>(snapshot.sequence,cbpc::capacity);
        for (auto i=snapshot.sequence-size; i<snapshot.sequence; ++i) {
            const auto& row=snapshot.events[i%cbpc::capacity];
            rows.push_back({{"senderForm",key.form},{"sequence",row.sequence},{"observedNs",row.ns},
                {"callbackFrame",row.frame ? Json(row.frame) : Json(nullptr)},
                {"name",cbpc::names[row.kind]},{"stringArg",std::string(row.label.data(),row.length)},
                {"numberArg",row.number}});
        }
        data.update({{"status",fresh?"armed":snapshot.dropped||missed?"partial":size?"observed":"no_matching_events"},
                     {"count",size},{"sequence",snapshot.sequence},{"dropped",snapshot.dropped},
                     {"unattributed",snapshot.unattributed},{"contentionDropsSinceLoad",missed},
                     {"windowStartNs",snapshot.start},{"windowEndNs",snapshot.last}});
        return nullptr;
    }
};
}
AUTOTEST_PLUGIN(CBPC)
