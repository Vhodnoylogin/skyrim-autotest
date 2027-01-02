#pragma once

#include "SEGameWindow.h"

#include <SKSE/Interfaces.h>
#include <Windows.h>

#include <atomic>

namespace autotest::observation {

class SKSETaskThread {
public:
    using ReadWindows = SEWindowCensus (*)(DWORD) noexcept;
    enum class Mode { deferred, seWindow, vrWindow };

    struct Lease {
        bool ready = false;
        SEWindowCensus windows;
    };

    struct Evidence {
        Mode mode;
        DWORD startup;
        DWORD submitter;
        DWORD probe;
        DWORD authority;
        DWORD current;
        DWORD wait;
        bool deferred;
    };

    SKSETaskThread() = default;
    SKSETaskThread(const SKSETaskThread&) = delete;
    SKSETaskThread& operator=(const SKSETaskThread&) = delete;

    ~SKSETaskThread()
    {
        if (threadHandle_) {
            CloseHandle(threadHandle_);
        }
    }

    // Called once during the synchronous SKSE load, before registering listeners.
    void CaptureStartup(Mode mode, ReadWindows readWindows) noexcept
    {
        if (startupId_) {
            return;
        }
        startupId_ = GetCurrentThreadId();
        mode_ = mode;
        readWindows_ = readWindows;
        if (mode_ != Mode::deferred) {
            RetainCurrent(startupId_);
        }
    }

    void Begin(const SKSE::TaskInterface* tasks) noexcept
    {
        if (mode_ == Mode::vrWindow || !tasks || probeStarted_.exchange(true)) {
            return;
        }
        const auto submitter = GetCurrentThreadId();
        submitterId_.store(submitter);
        submitting_.store(true);
        try {
            tasks->AddTask([this, submitter] {
                const auto dispatched = GetCurrentThreadId();
                probeId_.store(dispatched);
                if (dispatched == submitter && submitting_.load()) {
                    return;
                }
                // In SE the probe proves queue progress only. The original
                // handle and startup ID remain the separate access authority.
                if (mode_ == Mode::deferred) {
                    RetainCurrent(dispatched);
                }
                deferred_.store(true);
            });
        } catch (...) {
            OutputDebugStringA("Skyrim Autotest: could not queue the SKSE thread probe.\n");
        }
        submitting_.store(false);
    }

    bool Ready() const noexcept
    {
        return (mode_ != Mode::seWindow || deferred_.load()) && AuthorityWait() == WAIT_TIMEOUT;
    }

    bool Matches(DWORD thread) const noexcept
    {
        return thread != 0 && authorityId_.load() == thread && Ready();
    }

    bool IsCurrent() const noexcept { return Matches(GetCurrentThreadId()); }
    Mode DispatchMode() const noexcept { return mode_; }

    bool BlocksCurrentListener() const noexcept
    {
        // Self-wait on the anchor is prohibited even when its HWND is missing.
        return mode_ != Mode::deferred ? startupId_ == GetCurrentThreadId() : IsCurrent();
    }

    Lease Acquire() const noexcept
    {
        if (!Ready()) {
            return {};
        }
        if (mode_ == Mode::deferred) {
            return {true, {}};
        }
        const auto windows = readWindows_(GetCurrentProcessId());
        return {windows.complete && windows.candidates == 1 && windows.window
                    && windows.thread == authorityId_.load() && Ready(), windows};
    }

    Evidence Diagnose() const noexcept
    {
        const auto authority = authorityId_.load();
        return {mode_, startupId_, submitterId_.load(), probeId_.load(), authority,
                GetCurrentThreadId(), authority ? WaitForSingleObject(threadHandle_, 0) : WAIT_FAILED,
                deferred_.load()};
    }

private:
    DWORD AuthorityWait() const noexcept
    {
        return authorityId_.load() != 0 ? WaitForSingleObject(threadHandle_, 0) : WAIT_FAILED;
    }

    void RetainCurrent(DWORD thread) noexcept
    {
        const auto process = GetCurrentProcess();
        HANDLE handle = nullptr;
        if (DuplicateHandle(process, GetCurrentThread(), process, &handle, SYNCHRONIZE, FALSE, 0)) {
            threadHandle_ = handle;
            authorityId_.store(thread);
        }
    }

    Mode mode_ = Mode::deferred;
    DWORD startupId_ = 0;
    ReadWindows readWindows_ = ReadSEGameWindows;
    std::atomic_bool probeStarted_{false};
    std::atomic_bool submitting_{false};
    std::atomic_bool deferred_{false};
    std::atomic<DWORD> submitterId_{0};
    std::atomic<DWORD> probeId_{0};
    std::atomic<DWORD> authorityId_{0};
    HANDLE threadHandle_ = nullptr;
};

}
