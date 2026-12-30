// Use the production transport with the import and window of this fixture EXE.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#if __has_include("../../../main/native/observation/SEDirectPump.h")
#include "../../../main/native/observation/SEDirectPump.h"
#else
#include "../../native/observation/SEDirectPump.h"
#endif

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <future>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <vector>

namespace {
using namespace std::chrono_literals;
using autotest::observation::DirectPump;
using autotest::observation::SEWindowCensus;
using autotest::observation::VRDirectPumpRoute;

constexpr UINT fixtureMessage = WM_APP + 55;
constexpr DWORD seedError = 0x4213;
BOOL volatile outerBarrier;
BOOL volatile drainBarrier;
BOOL volatile otherBarrier;
unsigned foreignCalls;

void Require(bool condition, const char* reason)
{
    if (!condition) {
        throw std::runtime_error(reason);
    }
}

__declspec(noinline) BOOL OuterPeek(MSG& message)
{
    const auto result = PeekMessageA(&message, nullptr, 0, 0, PM_REMOVE);
    outerBarrier = result;
    return result;
}

__declspec(noinline) BOOL OtherPeek(MSG& message, UINT filter, UINT flags)
{
    const auto result = PeekMessageA(&message, nullptr, filter, filter, flags);
    otherBarrier = result;
    return result;
}

__declspec(noinline) BOOL DrainPeek(MSG& message)
{
    const auto result = PeekMessageA(&message, nullptr, 0, 0, PM_REMOVE);
    drainBarrier = result;
    return result;
}

struct FixtureImage {
    using Peek = BOOL (WINAPI*)(LPMSG, HWND, UINT, UINT, UINT);
    HMODULE module{};
    PVOID volatile* slot{};
    Peek original{};
    std::uintptr_t approved{};
    std::uintptr_t drain{};

    static const FixtureImage& Get() noexcept;

    bool Ready() const noexcept { return module && slot && original && approved; }

    std::uintptr_t CallerRva(const void* caller) const noexcept
    {
        const auto address = reinterpret_cast<std::uintptr_t>(caller);
        const auto base = reinterpret_cast<std::uintptr_t>(module);
        return address > base ? address - base : 0;
    }
};

PVOID volatile* FindImport(HMODULE module) noexcept
{
    const auto* base = reinterpret_cast<const BYTE*>(module);
    const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE || dos->e_lfanew <= 0 || dos->e_lfanew > 4096) {
        return nullptr;
    }
    const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->OptionalHeader.Magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC) {
        return nullptr;
    }
    const auto size = nt->OptionalHeader.SizeOfImage;
    const auto fits = [size](std::size_t offset, std::size_t count) {
        return offset <= size && count <= size - offset;
    };
    const auto directory = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!directory.VirtualAddress || !fits(directory.VirtualAddress, directory.Size)) {
        return nullptr;
    }
    const auto* entries = reinterpret_cast<const IMAGE_IMPORT_DESCRIPTOR*>(base + directory.VirtualAddress);
    PVOID volatile* found = nullptr;
    for (std::size_t i = 0; i < directory.Size / sizeof(*entries) && entries[i].Name; ++i) {
        const auto& entry = entries[i];
        if (!fits(entry.Name, sizeof("USER32.dll")) ||
            _strnicmp(reinterpret_cast<const char*>(base + entry.Name), "USER32.dll", sizeof("USER32.dll")) != 0) {
            continue;
        }
        if (!entry.OriginalFirstThunk || !entry.FirstThunk) {
            return nullptr;
        }
        for (std::size_t offset = 0; fits(entry.OriginalFirstThunk + offset, sizeof(IMAGE_THUNK_DATA64)) &&
             fits(entry.FirstThunk + offset, sizeof(IMAGE_THUNK_DATA64)); offset += sizeof(IMAGE_THUNK_DATA64)) {
            const auto* thunk = reinterpret_cast<const IMAGE_THUNK_DATA64*>(base + entry.OriginalFirstThunk + offset);
            const auto name = thunk->u1.AddressOfData;
            if (name == 0) {
                break;
            }
            if (IMAGE_SNAP_BY_ORDINAL64(name) || !fits(name, sizeof(WORD) + sizeof("PeekMessageA"))) {
                continue;
            }
            const auto* import = reinterpret_cast<const IMAGE_IMPORT_BY_NAME*>(base + name);
            if (std::strncmp(import->Name, "PeekMessageA", sizeof("PeekMessageA")) == 0) {
                if (found) {
                    return nullptr;
                }
                found = reinterpret_cast<PVOID volatile*>(const_cast<BYTE*>(base + entry.FirstThunk + offset));
            }
        }
    }
    return found;
}

// Use the function table to find exactly one direct call to our selected slot.
// The compiler must leave a call, with the volatile write following it.
std::uintptr_t FindCallerRva(const void* function, PVOID volatile* slot, HMODULE module) noexcept
{
    DWORD64 base = 0;
    const auto* bounds = RtlLookupFunctionEntry(reinterpret_cast<DWORD64>(function), &base, nullptr);
    if (!bounds || base != reinterpret_cast<DWORD64>(module)) {
        return 0;
    }
    const auto* begin = reinterpret_cast<const BYTE*>(base + bounds->BeginAddress);
    const auto* end = reinterpret_cast<const BYTE*>(base + bounds->EndAddress);
    if (end - begin < 6) {
        return 0;
    }
    std::uintptr_t result = 0;
    for (auto* call = begin; call <= end - 6; ++call) {
        if (call[0] != 0xFF || call[1] != 0x15) {
            continue;
        }
        std::int32_t displacement = 0;
        std::memcpy(&displacement, call + 2, sizeof(displacement));
        const auto returnAddress = reinterpret_cast<std::uintptr_t>(call + 6);
        if (returnAddress + displacement != reinterpret_cast<std::uintptr_t>(slot)) {
            continue;
        }
        if (result) {
            return 0;
        }
        result = returnAddress - base;
    }
    return result;
}

const FixtureImage& FixtureImage::Get() noexcept
{
    static const auto value = [] {
        FixtureImage image;
        image.module = GetModuleHandleW(nullptr);
        if (image.module) {
            image.slot = FindImport(image.module);
        }
        const auto user = GetModuleHandleW(L"user32.dll");
        if (image.slot && user) {
            image.original = reinterpret_cast<Peek>(GetProcAddress(user, "PeekMessageA"));
            image.approved = FindCallerRva(reinterpret_cast<const void*>(&OuterPeek), image.slot, image.module);
            image.drain = FindCallerRva(reinterpret_cast<const void*>(&DrainPeek), image.slot, image.module);
        }
        return image;
    }();
    return value;
}

struct FixtureRoute : VRDirectPumpRoute {
    static bool IsDrain(std::uintptr_t rva) noexcept { return rva == FixtureImage::Get().drain; }
    static bool AcceptsCaller(std::uintptr_t rva) noexcept
    {
        return rva == FixtureImage::Get().approved || (IsDrain(rva) && VRDirectPumpRoute::AcceptsCaller(0x005B6E01));
    }
};
using Pump = DirectPump<FixtureImage, FixtureRoute>;

BOOL WINAPI ForeignPeek(LPMSG message, HWND window, UINT min, UINT max, UINT flags)
{
    ++foreignCalls;
    return FixtureImage::Get().original(message, window, min, max, flags);
}

PVOID ReadSlot()
{
    const auto& image = FixtureImage::Get();
    PVOID value = nullptr;
    SIZE_T read = 0;
    Require(ReadProcessMemory(GetCurrentProcess(), const_cast<PVOID*>(image.slot), &value, sizeof(value), &read) &&
        read == sizeof(value), "could not read the fixture IAT pointer");
    return value;
}

DWORD Protection()
{
    const auto& image = FixtureImage::Get();
    MEMORY_BASIC_INFORMATION page{};
    Require(VirtualQuery(const_cast<PVOID*>(image.slot), &page, sizeof(page)) == sizeof(page) &&
        page.AllocationBase == image.module && page.Type == MEM_IMAGE && page.State == MEM_COMMIT,
        "fixture IAT is not a committed page in our own image");
    return page.Protect;
}

void SetProtection(DWORD expected, DWORD desired)
{
    const auto& image = FixtureImage::Get();
    Require(Protection() == expected, "unexpected fixture protect preimage");
    DWORD previous = 0;
    Require(VirtualProtect(const_cast<PVOID*>(image.slot), sizeof(PVOID), desired, &previous) &&
        previous == expected && Protection() == desired, "failed to change fixture page protection");
}

void ReplacePointer(PVOID expected, PVOID desired)
{
    const auto& image = FixtureImage::Get();
    Require(Protection() == PAGE_READWRITE, "fixture slot is not writeable");
    Require(InterlockedCompareExchangePointer(image.slot, desired, expected) == expected && ReadSlot() == desired,
        "fixture pointer compare/exchange failed");
}

std::vector<BYTE> IatPage()
{
    SYSTEM_INFO system{};
    GetSystemInfo(&system);
    const auto address = reinterpret_cast<std::uintptr_t>(FixtureImage::Get().slot);
    const auto* page = reinterpret_cast<const BYTE*>(address - address % system.dwPageSize);
    return {page, page + system.dwPageSize};
}

class Request {
public:
    Request(SEWindowCensus window, Pump::Sample sample, Pump::Clock::duration budget = 5s) :
        entered_(enteredPromise_.get_future()),
        release_(releasePromise_.get_future()),
        result_(std::async(std::launch::async, [this, window, sample = std::move(sample), budget] {
            const auto deadline = Pump::Clock::now() + budget;
            return Pump::Run(window, deadline, sample, [&] {
                enteredPromise_.set_value();
                release_.wait_until(deadline);
            });
        }))
    {}

    void AwaitArm() { Require(entered_.wait_for(2s) == std::future_status::ready, "fixture did not arm"); }

    const char* Finish()
    {
        releasePromise_.set_value();
        return result_.get();
    }

    const char* AwaitTimeout() { return result_.get(); }

    ~Request()
    {
        if (result_.valid()) {
            releasePromise_.set_value();
        }
    }

private:
    std::promise<void> enteredPromise_;
    std::future<void> entered_;
    std::promise<void> releasePromise_;
    std::future<void> release_;
    std::future<const char*> result_;
};

struct Forwarded {
    MSG message;
    DWORD lastError;
    BOOL found;
};

Forwarded ObserveForwarded()
{
    Forwarded result{};
    SetLastError(seedError);
    result.found = OtherPeek(result.message, fixtureMessage, PM_NOREMOVE);
    result.lastError = GetLastError();
    return result;
}

bool SameMessage(const MSG& a, const MSG& b)
{
    return a.hwnd == b.hwnd && a.message == b.message && a.wParam == b.wParam && a.lParam == b.lParam &&
        a.time == b.time && a.pt.x == b.pt.x && a.pt.y == b.pt.y;
}

void AwaitArmedSlot(PVOID original)
{
    const auto deadline = Pump::Clock::now() + 2s;
    while ((ReadSlot() == original || Protection() != PAGE_READONLY) && Pump::Clock::now() < deadline) {
        std::this_thread::sleep_for(1ms);
    }
    Require(ReadSlot() != original && Protection() == PAGE_READONLY, "effect request did not arm");
}

void CheckRestoredEffects(const SEWindowCensus& window, PVOID original)
{
    const auto startPage = IatPage();
    unsigned effects = 0;
    const auto write = [&](std::uintptr_t rva) {
        Require(rva == FixtureImage::Get().approved && GetCurrentThreadId() == window.thread,
                "effect used a foreign thread or unverified callsite");
        Require(ReadSlot() == original && Protection() == PAGE_READONLY && IatPage() == startPage,
                "effect ran before full import restoration");
        ++effects;
    };
    const auto arm = [&](Pump::Sample action, Pump::Clock::duration budget = 5s) {
        return std::async(std::launch::async, [&, action = std::move(action), budget] {
            return Pump::RunAfterRestore(window, Pump::Clock::now() + budget, action);
        });
    };
    MSG message{};
    {
        auto result = arm(write);
        AwaitArmedSlot(original);
        std::thread other([] { MSG value{}; OuterPeek(value); });
        other.join();
        Require(!OtherPeek(message, 0, PM_REMOVE) && effects == 0, "ineligible callback ran an effect");
        Require(PostThreadMessageW(window.thread, fixtureMessage, 7, 8) && OuterPeek(message) &&
                message.message == fixtureMessage && !DrainPeek(message) && effects == 0,
                "a drain site authorized an effect");
        Require(!OuterPeek(message) && result.get() == nullptr, "restored callback did not run");
        Require(!OuterPeek(message) && effects == 1, "one-shot effect repeated");
    }
    {
        auto result = arm(write, 300ms);
        AwaitArmedSlot(original);
        const auto error = result.get();
        Require(error && std::string_view(error) == "engine_action_deadline_elapsed",
                "undelivered action was not retired at timeout");
        Require(!OuterPeek(message) && effects == 1 && ReadSlot() == original && Protection() == PAGE_READONLY,
                "retired action ran or kept its import");
    }
    {
        auto result = arm(write);
        AwaitArmedSlot(original);
        const auto wrapper = ReadSlot();
        SetProtection(PAGE_READONLY, PAGE_READWRITE);
        Require(!OuterPeek(message), "unexpected message after changing the IAT protection");
        const auto error = result.get();
        Require(error && std::string_view(error) == "vr_pump_import_restore_unverified" && effects == 1,
                "unverified restoration permitted an effect");
        Require(Protection() == PAGE_READWRITE && ReadSlot() == wrapper && !OuterPeek(message) && effects == 1,
                "failed restoration changed a foreign page or repeated the effect");
        ReplacePointer(wrapper, original);
        SetProtection(PAGE_READWRITE, PAGE_READONLY);
    }
    {
        std::promise<void> waiterReturned;
        auto release = waiterReturned.get_future();
        auto result = arm([&](auto rva) {
            write(rva);
            Require(release.wait_for(2s) == std::future_status::ready, "submitter did not return within its bound");
            Require(ReadSlot() == original && Protection() == PAGE_READONLY,
                    "expired submitter changed the claimed import");
        }, 400ms);
        AwaitArmedSlot(original);
        auto waiter = std::async(std::launch::async, [&] {
            const auto error = result.get();
            waiterReturned.set_value();
            return error;
        });
        Require(!OuterPeek(message), "unexpected message in claimed-effect test");
        const auto error = waiter.get();
        Require(error && std::string_view(error) == "engine_action_deadline_elapsed",
                "claimed effect with unknown completion was reported as completed");
        Require(!OuterPeek(message) && effects == 2 && ReadSlot() == original && IatPage() == startPage,
                "expired claimed effect lost custody or repeated");
    }
}

void CheckFixture()
{
    const auto& image = FixtureImage::Get();
    Require(image.Ready(), "fixture import or callsite could not be identified");
    const auto original = reinterpret_cast<PVOID>(image.original);
    const auto foreign = reinterpret_cast<PVOID>(&ForeignPeek);
    Require(ReadSlot() == original && Protection() == PAGE_READONLY, "unexpected fixture IAT original");
    const auto other = FindCallerRva(reinterpret_cast<const void*>(&OtherPeek), image.slot, image.module);
    Require(other && other != image.approved, "compiler merged fixture callsites");
    const auto startPage = IatPage();
    const auto checkOriginal = [&] {
        Require(ReadSlot() == original && Protection() == PAGE_READONLY && IatPage() == startPage,
            "fixture IAT pointer, page protection or neighboring bytes changed");
    };
    const auto window = CreateWindowExW(0, L"STATIC", L"Autotest VR pump fixture", WS_OVERLAPPED,
        0, 0, 100, 100, nullptr, nullptr, image.module, nullptr);
    Require(window != nullptr, "could not create the fixture window");
    const auto owner = GetCurrentThreadId();
    const SEWindowCensus census{true, 1, window, owner};
    MSG drain{};
    while (PeekMessageW(&drain, nullptr, 0, 0, PM_REMOVE)) {
    }

    unsigned samples = 0;
    bool eligibleSample = false;
    const auto sample = [&](std::uintptr_t rva) {
        ++samples;
        eligibleSample = rva == image.approved && GetCurrentThreadId() == owner;
        SetLastError(0x4890);
    };

    Require(PostThreadMessageW(owner, fixtureMessage, 0x1A, 0x1B), "could not queue the fixture message");
    const auto originalForward = ObserveForwarded();
    Require(originalForward.found && originalForward.message.message == fixtureMessage,
        "could not observe the fixture message before arming");
    {
        Request request(census, sample);
        request.AwaitArm();
        Require(ReadSlot() != original && Protection() == PAGE_READONLY, "fixture import was not armed and sealed");
        const auto forwarded = ObserveForwarded();
        Require(forwarded.found == originalForward.found && forwarded.lastError == originalForward.lastError &&
            SameMessage(forwarded.message, originalForward.message) && samples == 0,
            "forwarding changed BOOL, message or last error");
        MSG message{};
        Require(OuterPeek(message) && message.message == fixtureMessage && samples == 0,
            "a real forwarded message was swallowed or incorrectly admitted");
        SetLastError(seedError);
        Require(!OtherPeek(message, 0, PM_REMOVE), "unexpected fixture queue input");
        const auto originalEmptyError = GetLastError();
        Require(samples == 0, "unexpected callsite dispatched a sample");
        SetLastError(seedError);
        Require(!OuterPeek(message) && GetLastError() == originalEmptyError, "empty call forwarding changed last error");
        Require(samples == 1 && eligibleSample && !OuterPeek(message) && samples == 1,
            "eligible callback was missed or repeated");
        Require(request.Finish() == nullptr, "qualified IAT restoration failed");
        checkOriginal();
    }
    {
        Request request(census, sample, 250ms);
        request.AwaitArm();
        std::thread notOwner([] {
            MSG value{};
            OuterPeek(value);
        });
        notOwner.join();
        Require(request.AwaitTimeout() == nullptr, "timed out IAT was not restored");
        MSG value{};
        Require(!OuterPeek(value) && samples == 1, "wrong-thread or retired callback ran");
        checkOriginal();
    }
    {
        Request request(census, sample);
        request.AwaitArm();
        MSG value{};
        Require(!OuterPeek(value) && samples == 2, "pre-conflict candidate was not sampled");
        const auto wrapper = ReadSlot();
        SetProtection(PAGE_READONLY, PAGE_READWRITE);
        ReplacePointer(wrapper, foreign);
        SetProtection(PAGE_READWRITE, PAGE_READONLY);
        const auto result = request.Finish();
        Require(result && std::string_view(result) == "vr_pump_import_restore_unverified",
            "sampled result was reported with unverified restoration");
        Require(ReadSlot() == foreign && Protection() == PAGE_READONLY, "restore overwrote the foreign pointer");
        Require(!OuterPeek(value) && foreignCalls == 1 && samples == 2, "foreign pointer did not remain live");
        SetProtection(PAGE_READONLY, PAGE_READWRITE);
        ReplacePointer(foreign, original);
        SetProtection(PAGE_READWRITE, PAGE_READONLY);
        checkOriginal();
    }
    {
        Request request(census, sample);
        request.AwaitArm();
        MSG value{};
        Require(!OuterPeek(value) && samples == 3, "pre-protection candidate was not sampled");
        const auto wrapper = ReadSlot();
        SetProtection(PAGE_READONLY, PAGE_READWRITE);
        const auto result = request.Finish();
        Require(result && std::string_view(result) == "vr_pump_import_restore_unverified",
            "sampled result was reported with changed page protection");
        Require(Protection() == PAGE_READWRITE && ReadSlot() == wrapper && !OuterPeek(value) && samples == 3,
            "unexpected protection was overwritten or retired wrapper sampled");
        ReplacePointer(wrapper, original);
        SetProtection(PAGE_READWRITE, PAGE_READONLY);
        checkOriginal();
    }
    CheckRestoredEffects(census, original);
    checkOriginal();
    {
        Require(image.drain && image.drain != image.approved && image.drain != other, "drain site is not distinct");
        unsigned drained = 0;
        Request request(census, [&](std::uintptr_t rva) {
            Require(rva == image.drain && GetCurrentThreadId() == owner, "wrong drain authority");
            ++drained;
        });
        request.AwaitArm();
        MSG message{};
        Require(!DrainPeek(message) && drained == 0, "orphaned drain admitted");
        Require(PostThreadMessageW(owner, fixtureMessage, 1, 2) && OuterPeek(message) &&
                !OtherPeek(message, 0, PM_REMOVE) && !DrainPeek(message) && drained == 0,
                "a foreign call left a pending cycle active");
        Require(PostThreadMessageW(owner, fixtureMessage, 7, 8) && PostThreadMessageW(owner, fixtureMessage, 9, 10),
                "queue fixture failed");
        Require(OuterPeek(message) && message.wParam == 7 && !drained, "primary message lost");
        Require(DrainPeek(message) && message.wParam == 9 && !drained, "nonempty drain sampled");
        Require(!DrainPeek(message) && drained == 1, "starved when the primary poll had input");
        Require(!DrainPeek(message) && !OuterPeek(message) && drained == 1, "duplicate drain read");
        Require(request.Finish() == nullptr, "drain did not restore");
        checkOriginal();
    }
    Require(DestroyWindow(window), "could not close the fixture window");
}
}

int main()
{
    try {
        CheckFixture();
        std::cout << "{\"status\":\"passed\",\"checks\":[\"forwarding_and_one_sample\","
                     "\"wrong_thread_and_timeout\",\"foreign_pointer_conflict\",\"protection_conflict\","
                     "\"paired_empty_drain\",\"effect_after_restoration\",\"effect_timeout_before_claim\","
                     "\"effect_restoration_conflict\",\"effect_claim_before_timeout\"]}\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
