// Optional scenario fixture. No dependency on Autotest or DevBench.
// An explicit player mod event emits one known SKSE prompt and an acknowledgement.
// Never built into a player package.
#include <atomic>
#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>

namespace {
struct Reply final : RE::IMessageBoxCallback {
#ifdef OBSERVER_SE104
    void Run(std::uint8_t button) override {
#else
    void Run(Message button) override {
#endif
        if (static_cast<unsigned>(button)==0)
            SKSE::GetTaskInterface()->AddTask([] { RE::DebugMessageBox("AT fixture acknowledged"); });
    }
};
void prompt() {
    auto* ui=RE::UI::GetSingleton();
    if (!ui || ui->IsMenuOpen("MessageBoxMenu") || ui->IsMenuOpen("Main Menu") ||
        ui->IsMenuOpen("Loading Menu")) return;
    RE::BSString body("AT fixture prompt");
    RE::BSTArray<RE::BSString> buttons;
    buttons.emplace_back("Record");
    RE::BSTSmartPointer<RE::IMessageBoxCallback> reply(new Reply());
#ifdef OBSERVER_SE104
    RE::MessageBoxMenu::Create(body,reply,0,4,10,buttons);
#else
    // The older VR SDK's CreateMessage (51420) wraps a plain function
    // pointer. An IMessageBoxCallback must use the typed overload (51421).
    const REL::IDDatabase::Offset2ID ids;
    for (const auto& item:ids) {
        if(item.id!=51421 || !item.offset) continue;
        using Create=bool(*)(RE::BSString&,const RE::BSTSmartPointer<RE::IMessageBoxCallback>&,
            std::uint8_t,std::int32_t,std::int32_t,const RE::BSTArray<RE::BSString>&);
        REL::Relocation<Create> create{REL::ID(51421)};
        create(body,reply,0,4,10,buttons);
        break;
    }
#endif
}
struct Trigger final : RE::BSTEventSink<SKSE::ModCallbackEvent> {
    std::atomic<bool> sent{false};
    RE::BSEventNotifyControl ProcessEvent(const SKSE::ModCallbackEvent* event,
        RE::BSTEventSource<SKSE::ModCallbackEvent>*) override {
        if (event && event->eventName=="ATMessageSource_Show" && event->sender &&
            event->sender->GetFormID()==0x14 && !sent.exchange(true))
            SKSE::GetTaskInterface()->AddTask(prompt);
        return RE::BSEventNotifyControl::kContinue;
    }
} trigger;
void onMessage(SKSE::MessagingInterface::Message* message) {
    if (message && message->type==SKSE::MessagingInterface::kDataLoaded)
        if (auto* events=SKSE::GetModCallbackEventSource()) events->AddEventSink(&trigger);
}
}

#ifdef OBSERVER_SE104
extern "C" __declspec(dllexport) constinit SKSE::PluginVersionData SKSEPlugin_Version=[] {
    SKSE::PluginVersionData data{};
    data.PluginVersion({1,0,0,0});
    data.PluginName("ATMessageSource");
    data.AuthorName("Vhodnoylogin");
    data.UsesAddressLibrary();
    data.UsesUpdatedStructs();
    return data;
}();
#endif
extern "C" __declspec(dllexport) bool __cdecl SKSEPlugin_Query(const SKSE::QueryInterface* skse,SKSE::PluginInfo* info) {
    if (!skse || !info || skse->IsEditor()) return false;
    info->infoVersion=SKSE::PluginInfo::kVersion;
    info->name="ATMessageSource";
    info->version=1;
    return true;
}
extern "C" __declspec(dllexport) bool __cdecl SKSEPlugin_Load(const SKSE::LoadInterface* skse) {
    if (!skse || skse->IsEditor()) return false;
    SKSE::Init(skse);
    auto* bus=SKSE::GetMessagingInterface();
    return bus && SKSE::GetTaskInterface() && bus->RegisterListener(onMessage);
}
