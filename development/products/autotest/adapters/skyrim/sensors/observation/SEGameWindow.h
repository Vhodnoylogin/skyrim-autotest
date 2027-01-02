#pragma once

#include <Windows.h>

#include <string_view>

namespace autotest::observation {

struct SEWindowCensus {
    bool complete = false;
    unsigned candidates = 0;
    HWND window = nullptr;
    DWORD thread = 0;
};

inline SEWindowCensus ReadGameWindows(DWORD process, std::wstring_view expectedClass) noexcept
{
    struct Search {
        DWORD process;
        std::wstring_view expectedClass;
        SEWindowCensus result;
    } search{process, expectedClass, {}};
    const auto visit = [](HWND window, LPARAM context) -> BOOL {
        auto& state = *reinterpret_cast<Search*>(context);
        DWORD ownerProcess = 0;
        const auto thread = GetWindowThreadProcessId(window, &ownerProcess);
        if (!thread) {
            return FALSE;
        }
        if (ownerProcess != state.process || !IsWindowVisible(window)) {
            return TRUE;
        }

        wchar_t className[256]{};
        const int length = GetClassNameW(window, className, 256);
        if (length <= 0 || length == 255) {
            return FALSE;
        }
        if (std::wstring_view(className, static_cast<unsigned>(length)) != state.expectedClass) {
            return TRUE;
        }
        SetLastError(ERROR_SUCCESS);
        const auto owner = GetWindow(window, GW_OWNER);
        if (!owner && GetLastError() != ERROR_SUCCESS) {
            return FALSE;
        }
        SetLastError(ERROR_SUCCESS);
        const auto style = GetWindowLongPtrW(window, GWL_EXSTYLE);
        if (!style && GetLastError() != ERROR_SUCCESS) {
            return FALSE;
        }
        if (!owner && !(style & WS_EX_TOOLWINDOW)) {
            auto& result = state.result;
            ++result.candidates;
            result.window = window;
            result.thread = thread;
        }
        return TRUE;
    };
    search.result.complete = EnumWindows(visit, reinterpret_cast<LPARAM>(&search)) != FALSE;
    return search.result;
}

inline SEWindowCensus ReadSEGameWindows(DWORD process) noexcept
{
    return ReadGameWindows(process, L"Skyrim Special Edition");
}

inline SEWindowCensus ReadVRGameWindows(DWORD process) noexcept
{
    return ReadGameWindows(process, L"Skyrim VR");
}

}
