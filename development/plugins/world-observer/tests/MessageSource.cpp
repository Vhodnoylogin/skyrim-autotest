// Optional scenario fixture. No dependency on Autotest or DevBench.
// On the first journal close, emit a known SKSE prompt and an acknowledgement.
// Never built into a player package.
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
#ifdef OBSERVER_SE104
    RE::BSString body("AT fixture prompt");
    RE::BSTArray<RE::BSString> buttons;
    buttons.emplace_back("Record");
    RE::BSTSmartPointer<RE::IMessageBoxCallback> reply(new Reply());
    RE::MessageBoxMenu::Create(body,reply,0,4,10,buttons);
#else
    RE::CreateMessage("AT fixture prompt",new Reply(),0,4,10,"Record",nullptr);
#endif
}
struct Journal final : RE::BSTEventSink<RE::MenuOpenCloseEvent> {
    bool observed{},sent{};
    RE::BSEventNotifyControl ProcessEvent(const RE::MenuOpenCloseEvent* event,
        RE::BSTEventSource<RE::MenuOpenCloseEvent>*) override {
        if (!sent && event && event->menuName=="Journal Menu") {
            if (event->opening) observed=true;
            else if (observed) {
                sent=true;
                SKSE::GetTaskInterface()->AddTask(prompt);
            }
        }
        return RE::BSEventNotifyControl::kContinue;
    }
} journal;
void onMessage(SKSE::MessagingInterface::Message* message) {
    if (message && message->type==SKSE::MessagingInterface::kDataLoaded)
        if (auto* ui=RE::UI::GetSingleton()) ui->AddEventSink<RE::MenuOpenCloseEvent>(&journal);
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
