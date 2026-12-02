#pragma once

#include <SKSE/Interfaces.h>
#include <Windows.h>

#include <atomic>

namespace autotest::observation {

// Bind the thread only from a deferred task dispatched by the SKSE queue.
// SKSE lifecycle notifications need not run on that thread.
class SKSETaskThread {
public:
    SKSETaskThread() = default;
    SKSETaskThread(const SKSETaskThread&) = delete;
    SKSETaskThread& operator=(const SKSETaskThread&) = delete;

    ~SKSETaskThread()
    {
        if (threadHandle_) {
            CloseHandle(threadHandle_);
        }
    }

    void Begin(const SKSE::TaskInterface* tasks) noexcept
    {
        if (!tasks || probeStarted_.exchange(true)) {
            return;
        }
        const auto submitter = GetCurrentThreadId();
        submitting_.store(true);
        try {
            tasks->AddTask([this, submitter] {
                const auto dispatched = GetCurrentThreadId();
                if (dispatched == submitter && submitting_.load()) {
                    return;
                }
                // Holding the original thread handle prevents a reused numeric
                // thread ID from passing admission after its dispatcher exits.
                const auto process = GetCurrentProcess();
                HANDLE handle = nullptr;
                if (DuplicateHandle(process, GetCurrentThread(), process, &handle, SYNCHRONIZE, FALSE, 0)) {
                    threadHandle_ = handle;
                    threadId_.store(dispatched);
                }
            });
        } catch (...) {
            OutputDebugStringA("Skyrim Autotest: could not queue the SKSE thread probe.\n");
        }
        submitting_.store(false);
    }

    bool Ready() const noexcept
    {
        return threadId_.load() != 0 && WaitForSingleObject(threadHandle_, 0) == WAIT_TIMEOUT;
    }

    bool Matches(DWORD thread) const noexcept
    {
        return thread != 0 && threadId_.load() == thread && Ready();
    }

    bool IsCurrent() const noexcept { return Matches(GetCurrentThreadId()); }

private:
    std::atomic_bool probeStarted_{false};
    std::atomic_bool submitting_{false};
    std::atomic<DWORD> threadId_{0};
    HANDLE threadHandle_ = nullptr;
};

}
