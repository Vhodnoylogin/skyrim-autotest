#pragma once

#include <Windows.h>

#include <cwchar>
#include <memory>
#include <new>

namespace autotest::observation {

// Independent provider DLLs share the game's one import slot. A semaphore
// lets the last request reference release the token on either thread.
class SEPumpPermit {
public:
    static std::unique_ptr<SEPumpPermit> TryAcquire(DWORD* waitResult = nullptr) noexcept
    {
        if (waitResult) {
            *waitResult = WAIT_FAILED;
        }
        FILETIME birth{}, exit{}, kernel{}, user{};
        if (!GetProcessTimes(GetCurrentProcess(), &birth, &exit, &kernel, &user)) {
            return {};
        }
        wchar_t name[96]{};
        if (swprintf_s(name, L"Local\\SkyrimAutotest.SEPump.1.%08lX.%08lX%08lX",
                       GetCurrentProcessId(), birth.dwHighDateTime, birth.dwLowDateTime) < 0) {
            return {};
        }
        std::unique_ptr<SEPumpPermit> permit(new (std::nothrow) SEPumpPermit);
        if (!permit) {
            return {};
        }
        permit->semaphore_ = CreateSemaphoreW(nullptr, 1, 1, name);
        if (!permit->semaphore_) {
            return {};
        }
        const auto status = WaitForSingleObject(permit->semaphore_, 0);
        if (waitResult) {
            *waitResult = status;
        }
        if (status != WAIT_OBJECT_0) {
            return {};
        }
        permit->held_ = true;
        return permit;
    }

    ~SEPumpPermit()
    {
        if (held_) {
            ReleaseSemaphore(semaphore_, 1, nullptr);
        }
        if (semaphore_) {
            CloseHandle(semaphore_);
        }
    }

    SEPumpPermit(const SEPumpPermit&) = delete;
    SEPumpPermit& operator=(const SEPumpPermit&) = delete;

private:
    SEPumpPermit() = default;
    HANDLE semaphore_ = nullptr;
    bool held_ = false;
};

}
