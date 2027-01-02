#pragma once

#include "SEDirectPumpImage.h"
#include "SEGameWindow.h"
#include "SEPumpPermit.h"

#include <intrin.h>

#include <array>
#include <atomic>
#include <chrono>
#include <functional>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <utility>

namespace autotest::observation {

enum class DirectPumpFailure {
    window_owner_changed,
    already_armed,
    permit_unavailable,
    previous_read_in_progress,
    image_unverified,
    import_conflict,
    wrapper_lifetime_unverified,
    import_restore_unverified,
    import_protection_unverified,
    wait_failed,
};

struct SEDirectPumpRoute {
    static constexpr bool AcceptsCaller(std::uintptr_t rva) noexcept
    {
        return rva == 0x65139D || rva == 0x6513D2;
    }

    static constexpr std::array errors{
        "se_pump_window_owner_changed",
        "se_pump_already_armed",
        "se_pump_permit_unavailable",
        "se_pump_previous_read_in_progress",
        "se_pump_image_unverified",
        "se_pump_import_conflict",
        "se_pump_wrapper_lifetime_unverified",
        "se_pump_import_restore_unverified",
        "se_pump_import_protection_unverified",
        "se_pump_wait_failed",
    };
};

struct VRDirectPumpRoute {
    static constexpr bool IsDrain(std::uintptr_t rva) noexcept
    {
        return rva == vrDrainPumpReturnRva;
    }

    static constexpr bool AcceptsCaller(std::uintptr_t rva) noexcept
    {
        return rva == vrPrimaryPumpReturnRva || IsDrain(rva);
    }

    static constexpr std::array errors{
        "vr_pump_window_owner_changed",
        "vr_pump_already_armed",
        "vr_pump_permit_unavailable",
        "vr_pump_previous_read_in_progress",
        "vr_pump_image_unverified",
        "vr_pump_import_conflict",
        "vr_pump_wrapper_lifetime_unverified",
        "vr_pump_import_restore_unverified",
        "vr_pump_import_protection_unverified",
        "vr_pump_wait_failed",
    };
};

// The request retains the game process's single import permit through
// restoration and while an entered callback may still have custody.
template <class Image, class Route>
class DirectPump {
public:
    using Clock = std::chrono::steady_clock;
    using Sample = std::function<void(std::uintptr_t)>;
    using Wait = std::function<void()>;

    static constexpr bool AcceptsCaller(std::uintptr_t rva) noexcept
    {
        return Route::AcceptsCaller(rva);
    }

    static const char* Run(const SEWindowCensus& window, Clock::time_point deadline, Sample sample, Wait wait)
    {
        return RunImpl(window, deadline, std::move(sample), std::move(wait), false);
    }

    // One effect may run only after the callback restores the original import.
    // A caller timing out while the callback holds custody must not disarm it.
    static const char* RunAfterRestore(const SEWindowCensus& window, Clock::time_point deadline, Sample action)
    {
        return RunImpl(window, deadline, std::move(action), {}, true);
    }

private:
    static const char* RunImpl(const SEWindowCensus& window, Clock::time_point deadline,
                               Sample sample, Wait wait, bool restoreBeforeSample)
    {
        if (!OwnsWindow(window) || window.thread == GetCurrentThreadId()) {
            return Failure(DirectPumpFailure::window_owner_changed);
        }
        if (Clock::now() >= deadline) {
            return "snapshot_deadline_elapsed";
        }
        DWORD permitWait = WAIT_FAILED;
        auto permit = SEPumpPermit::TryAcquire(&permitWait);
        if (!permit) {
            return permitWait == WAIT_TIMEOUT ? Failure(DirectPumpFailure::already_armed) : Failure(DirectPumpFailure::permit_unavailable);
        }
        std::unique_lock idle(sampleMutex_, std::try_to_lock);
        if (!idle.owns_lock()) {
            return Failure(DirectPumpFailure::previous_read_in_progress);
        }
        const auto& image = Image::Get();
        if (!image.Ready()) {
            return Failure(DirectPumpFailure::image_unverified);
        }
        const auto original = reinterpret_cast<PVOID>(image.original);
        if (!Matches(image, original)) {
            return Failure(DirectPumpFailure::import_conflict);
        }
        if (!PinWrapper()) {
            return Failure(DirectPumpFailure::wrapper_lifetime_unverified);
        }
        auto request = std::make_shared<Pending>(std::move(permit), image, window, deadline,
                                                  std::move(sample), restoreBeforeSample);
        if (!OwnsWindow(window)) {
            return Failure(DirectPumpFailure::window_owner_changed);
        }
        if (Clock::now() >= deadline) {
            return "snapshot_deadline_elapsed";
        }
        downstream_.store(image.original);
        pending_.store(request);
        const auto armed = Exchange(image, original, Wrapper());
        if (armed != Change::done) {
            Retire(*request);
            if (armed == Change::readback && Disarm(image)) {
                return Failure(DirectPumpFailure::import_restore_unverified);
            }
            if (armed == Change::unrestored) {
                return Failure(DirectPumpFailure::import_restore_unverified);
            }
            return armed == Change::conflict ? Failure(DirectPumpFailure::import_conflict) : Failure(DirectPumpFailure::import_protection_unverified);
        }
        idle.unlock();

        if (restoreBeforeSample) {
            return WaitForRestoredAction(*request);
        }
        try {
            if (Clock::now() < deadline) {
                wait();
            }
        } catch (...) {
            Retire(*request);
            const char* restoration = Disarm(image);
            return restoration ? restoration : Failure(DirectPumpFailure::wait_failed);
        }
        Retire(*request);
        return Disarm(image);
    }

    static constexpr const char* Failure(DirectPumpFailure failure) noexcept
    {
        return Route::errors[static_cast<std::size_t>(failure)];
    }

    enum class Stage { pending, reading, retired };

    struct Pending {
        Pending(std::unique_ptr<SEPumpPermit> custody, const Image& selected, SEWindowCensus owner,
                Clock::time_point expires, Sample callback, bool restoreFirst) :
            permit(std::move(custody)), image(selected), window(owner), deadline(expires), sample(std::move(callback)),
            completion(restoreFirst ? std::optional{std::promise<const char*>{}} : std::nullopt) {}

        const std::unique_ptr<SEPumpPermit> permit;
        const Image& image;
        const SEWindowCensus window;
        const Clock::time_point deadline;
        const Sample sample;
        std::optional<std::promise<const char*>> completion;
        std::atomic<Stage> stage{Stage::pending};
        // Only the window owner touches this, at outermost depth. Never
        // transfer a partial dispatch cycle to a later request.
        bool draining = false;
    };

    enum class Change { done, conflict, protection, readback, unrestored };

    static PVOID Wrapper() noexcept { return reinterpret_cast<PVOID>(&Intercept); }

    static bool OwnsWindow(const SEWindowCensus& window) noexcept
    {
        if (!window.complete || window.candidates != 1 || !window.window || !window.thread) {
            return false;
        }
        DWORD process = 0;
        return GetWindowThreadProcessId(window.window, &process) == window.thread && process == GetCurrentProcessId();
    }

    static bool PinWrapper() noexcept
    {
        static const bool pinned = [] {
            HMODULE handle = nullptr;
            return GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN,
                                      reinterpret_cast<LPCWSTR>(Wrapper()), &handle) != FALSE;
        }();
        return pinned;
    }

    static bool Matches(const Image& image, PVOID expected) noexcept
    {
        PVOID observed = nullptr;
        SIZE_T read = 0;
        return ReadProcessMemory(GetCurrentProcess(), const_cast<PVOID*>(image.slot), &observed,
                                 sizeof(observed), &read) && read == sizeof(observed) && observed == expected;
    }

    static bool HasProtection(const Image& image, DWORD protection) noexcept
    {
        MEMORY_BASIC_INFORMATION page{};
        return GetModuleHandleW(nullptr) == image.module &&
            VirtualQuery(const_cast<PVOID*>(image.slot), &page, sizeof(page)) == sizeof(page) &&
            page.AllocationBase == image.module && page.State == MEM_COMMIT && page.Type == MEM_IMAGE &&
            page.Protect == protection;
    }

    static bool CompareSlot(PVOID volatile* slot, PVOID expected, PVOID replacement) noexcept
    {
        __try {
            return InterlockedCompareExchangePointer(slot, replacement, expected) == expected;
        } __except (GetExceptionCode() == EXCEPTION_ACCESS_VIOLATION
                        ? EXCEPTION_EXECUTE_HANDLER : EXCEPTION_CONTINUE_SEARCH) {
            return false;
        }
    }

    static bool RestoreProtection(const Image& image, DWORD protection) noexcept
    {
        DWORD previous = 0;
        return HasProtection(image, PAGE_READWRITE) &&
            VirtualProtect(const_cast<PVOID*>(image.slot), sizeof(PVOID), protection, &previous) &&
            previous == PAGE_READWRITE && HasProtection(image, protection);
    }

    static Change Exchange(const Image& image, PVOID expected, PVOID replacement) noexcept
    {
        // The caller verified the import before arming. For restoration, a
        // change at a read callsite must not prevent releasing our own slot.
        auto* const address = const_cast<PVOID*>(image.slot);
        if (!HasProtection(image, PAGE_READONLY)) {
            return Change::protection;
        }
        DWORD previous = 0;
        if (!VirtualProtect(address, sizeof(PVOID), PAGE_READWRITE, &previous)) {
            return Change::protection;
        }
        const bool ownsPageChange = previous == PAGE_READONLY;
        const bool swapped = ownsPageChange && HasProtection(image, PAGE_READWRITE) &&
            CompareSlot(image.slot, expected, replacement);
        if (!RestoreProtection(image, previous)) {
            if (swapped && replacement == Wrapper() && HasProtection(image, PAGE_READWRITE)) {
                // Installation is unverified. Only undo our own pointer.
                CompareSlot(image.slot, replacement, expected);
            }
            if (HasProtection(image, PAGE_READWRITE)) {
                RestoreProtection(image, previous);
            }
            return Change::unrestored;
        }
        if (!ownsPageChange) {
            return Change::protection;
        }
        if (!swapped) {
            return Change::conflict;
        }
        return HasProtection(image, PAGE_READONLY) && Matches(image, replacement) ? Change::done : Change::readback;
    }

    static void Retire(Pending& request) noexcept
    {
        request.stage.store(Stage::retired);
        pending_.store({});
    }

    static const char* Disarm(const Image& image) noexcept
    {
        const auto original = reinterpret_cast<PVOID>(image.original);
        return Exchange(image, Wrapper(), original) == Change::done ? nullptr : Failure(DirectPumpFailure::import_restore_unverified);
    }

    static const char* WaitForRestoredAction(Pending& request)
    {
        auto result = request.completion->get_future();
        if (result.wait_until(request.deadline) == std::future_status::ready) {
            return result.get();
        }
        auto expected = Stage::pending;
        if (request.stage.compare_exchange_strong(expected, Stage::retired)) {
            pending_.store({});
            if (const char* error = Disarm(request.image)) {
                return error;
            }
        }
        return "engine_action_deadline_elapsed";
    }

    static void CompleteRestoredAction(Pending& request, std::uintptr_t rva)
    {
        const char* error = Disarm(request.image);
        pending_.store({});
        if (!error && !OwnsWindow(request.window)) {
            error = Failure(DirectPumpFailure::window_owner_changed);
        }
        if (!error && Clock::now() >= request.deadline) {
            error = "engine_action_deadline_elapsed";
        }
        if (!error) {
            try {
                request.sample(rva);
            } catch (...) {
                error = "engine_action_callback_failed";
            }
        }
        request.completion->set_value(error);
    }

    static void TrySample(Pending& request, std::uintptr_t rva)
    {
        std::unique_lock reader(sampleMutex_, std::try_to_lock);
        if (!reader.owns_lock() || !request.image.Ready() || !Matches(request.image, Wrapper()) ||
            Clock::now() >= request.deadline) {
            return;
        }
        auto expected = Stage::pending;
        if (!request.stage.compare_exchange_strong(expected, Stage::reading)) {
            return;
        }
        if (request.completion) {
            CompleteRestoredAction(request, rva);
        } else if (request.stage.load() == Stage::reading && Clock::now() < request.deadline) {
            request.sample(rva);
        }
    }

    static bool EmptyReadSite(Pending& request, std::uintptr_t rva, BOOL result) noexcept
    {
        const bool approved = AcceptsCaller(rva);
        if constexpr (requires { Route::IsDrain(rva); }) {
            if (approved && Route::IsDrain(rva)) {
                // An empty second call alone cannot prove a complete cycle.
                // Effects are still confined to the primary site.
                return !result && std::exchange(request.draining, false) && !request.completion;
            }
            request.draining = approved && result;
        }
        return approved && !result;
    }

    static __declspec(noinline) BOOL WINAPI Intercept(LPMSG message, HWND window, UINT minimum, UINT maximum,
                                                      UINT remove) noexcept
    {
        const DWORD entryError = GetLastError();
        const void* const caller = _ReturnAddress();
        const auto original = downstream_.load();
        ++depth_;
        BOOL result;
        DWORD originalError;
        {
            const auto request = depth_ == 1 && message && !window && minimum == 0 && maximum == 0 && remove == PM_REMOVE
                ? pending_.load() : nullptr;
            const auto rva = request ? request->image.CallerRva(caller) : 0;

            SetLastError(entryError);
            result = original(message, window, minimum, maximum, remove);
            originalError = GetLastError();

            if (request && request->window.thread == GetCurrentThreadId() &&
                request->stage.load() == Stage::pending && Clock::now() < request->deadline &&
                EmptyReadSite(*request, rva, result)) {
                try {
                    TrySample(*request, rva);
                } catch (...) {
                    // Let the owner time out and retire the import rather than unwind into the game.
                }
            }
        }
        --depth_;
        SetLastError(originalError);
        return result;
    }

    static inline std::mutex sampleMutex_;
    static inline std::atomic<std::shared_ptr<Pending>> pending_;
    static inline std::atomic<typename Image::Peek> downstream_{nullptr};
    static inline thread_local unsigned depth_ = 0;
};

using SEDirectPump = DirectPump<SEDirectPumpImage, SEDirectPumpRoute>;
using VRDirectPump = DirectPump<VRDirectPumpImage, VRDirectPumpRoute>;

}
