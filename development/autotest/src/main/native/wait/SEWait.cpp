// The SE job lists for normal animation and hourly wait updates overlap.
// Borrow Main::freezeTime at a frame boundary, leaving StartWaiting and every
// AdvanceSleepWaitTick to Skyrim. Never adjust the calendar or queue an input.
#include <SKSE/SKSE.h>
#include <RE/M/Main.h>
#include <RE/P/PlayerCamera.h>
#include <RE/P/PlayerCharacter.h>
#include <RE/S/ScriptEventSourceHolder.h>
#include <RE/T/TESWaitStopEvent.h>
#include <RE/U/UI.h>
#include "SEGameWindow.h"
#include "WaitScope.h"

// A named namespace keeps the listener's MSVC type name independent of
// the checkout path, including when rebuilt from the portable source tree.
namespace autotest::se_wait {
using namespace autotest::wait;

Scope guard;
Page* page{};
HANDLE channel{};
UINT_PTR timer{};
std::atomic<bool> loaded{};
HWND window{};

// SKSE tasks can run on a job worker. These notifications record evidence
// only. All accesses to the game state happen on the verified window thread.
struct Listener final : RE::BSTEventSink<RE::TESWaitStartEvent>, RE::BSTEventSink<RE::TESWaitStopEvent> {
    RE::BSEventNotifyControl ProcessEvent(const RE::TESWaitStartEvent*,
        RE::BSTEventSource<RE::TESWaitStartEvent>*) override
    {
        guard.events.begin(GetCurrentThreadId());
        return RE::BSEventNotifyControl::kContinue;
    }
    RE::BSEventNotifyControl ProcessEvent(const RE::TESWaitStopEvent* event,
        RE::BSTEventSource<RE::TESWaitStopEvent>*) override
    {
        guard.events.end(GetCurrentThreadId(), !event || event->interrupted);
        return RE::BSEventNotifyControl::kContinue;
    }
} listener;

void onMessage(SKSE::MessagingInterface::Message* message)
{
    if (!message || message->type != SKSE::MessagingInterface::kDataLoaded) return;
    if (auto* source = RE::ScriptEventSourceHolder::GetSingleton()) {
        source->AddEventSink<RE::TESWaitStartEvent>(&listener);
        source->AddEventSink<RE::TESWaitStopEvent>(&listener);
        loaded = true;
    }
}

void CALLBACK onFrame(HWND, UINT, UINT_PTR id, DWORD) noexcept
{
    if (timer != id || !loaded) return;
    if (std::atomic_ref(page->state).load() == loading) std::atomic_ref(page->state).store(idle);
    if (guard.state == idle && std::atomic_ref(page->request).load() != arm) return;

    auto* main = RE::Main::GetSingleton();
    if (!main) return;
    auto& flags = main->GetRuntimeData();
    auto* player = RE::PlayerCharacter::GetSingleton();
    auto* ui = RE::UI::GetSingleton();
    auto* camera = RE::PlayerCamera::GetSingleton();
    if (guard.state == idle) {
        const auto windows = autotest::observation::ReadSEGameWindows(GetCurrentProcessId());
        window = windows.complete && windows.candidates == 1 ? windows.window : nullptr;
    }
    DWORD pid{};
    bool eligible = window && GetWindowThreadProcessId(window, &pid) == GetCurrentThreadId() &&
        pid == GetCurrentProcessId() && player && ui && !ui->GameIsPaused() &&
        camera && !camera->IsInFreeCameraMode() && !flags.quitGame && !flags.resetGame &&
        !flags.fullReset && !flags.reloadContent && !flags.freezeNextFrame;
    guard.step(*page, GetCurrentThreadId(), flags.freezeTime, eligible,
               player && player->GetPlayerFlags().sleeping, GetTickCount64());
}

Page* createPage()
{
    FILETIME created{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(GetCurrentProcess(), &created, &exit, &kernel, &user)) return nullptr;
    const auto birth = (std::uint64_t(created.dwHighDateTime) << 32) | created.dwLowDateTime;
    const auto pid = GetCurrentProcessId();
    wchar_t name[128];
    if (swprintf_s(name, L"Local\\SkyrimAutotest.SE.Wait.v1.%lu.%llu", pid, birth) <= 0) return nullptr;
    auto handle = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, sizeof(Page), name);
    if (!handle) return nullptr;
    const auto existing = GetLastError() == ERROR_ALREADY_EXISTS;
    auto* result = existing ? nullptr : static_cast<Page*>(MapViewOfFile(handle, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(Page)));
    if (!result) {
        CloseHandle(handle);
        return nullptr;
    }
    // The view alone keeps the bytes alive, but not the name used by the launcher.
    channel = handle;
    *result = {1, pid, birth, GetCurrentThreadId()};
    return result;
}
}  // namespace autotest::se_wait

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestSEWait",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Dependent,
    .RuntimeCompatibility = SKSE::VersionIndependence::AddressLibrary
});

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    using namespace autotest::se_wait;
    if (!load || load->IsEditor()) return false;
    const auto runtime = load->RuntimeVersion();
    if (runtime.major() != 1 || runtime.minor() < 5) return false;
    if (runtime != SKSE::RUNTIME_SSE_1_7_104) return true;  // no timer or shared page
    if (REL::Module::IsVR() || REL::Module::get().version() != runtime) return false;
    SKSE::Init(load, SKSE::InitInfo{.log = false});
    auto* messages = SKSE::GetMessagingInterface();
    if (!messages || !(page = createPage())) return false;
    // A thread timer executes on the same message pump as the game window.
    // The view and timer live only in this disposable game process.
    timer = SetTimer(nullptr, 0, 16, onFrame);
    if (timer && messages->RegisterListener(onMessage)) return true;
    if (timer) KillTimer(nullptr, timer);
    UnmapViewOfFile(page);
    CloseHandle(channel);
    return false;
}
