#pragma once
#include "UiSupport.h"

namespace observer::world::framework {
using namespace ui_support;

// SKSE Menu Framework public window contract, v3. Never load a DLL or
// access private ImGui state. Only the published main window can be changed.
struct Window { std::atomic<bool> open; std::atomic<bool> blockInput; };
struct Api {
    HMODULE module=GetModuleHandleW(L"SKSEMenuFramework.dll");
    template<class T> T resolve(const char* name) const {
        return module?reinterpret_cast<T>(GetProcAddress(module,name)):nullptr;
    }
    std::uint32_t (*api)()=resolve<std::uint32_t(*)()>("GetMenuFrameworkAPIVersion");
    float (*version)()=resolve<float(*)()>("GetMenuFrameworkVersion");
    Window* (*mainWindow)()=resolve<Window*(*)()>("GetMainWindow");
    bool (*blocking)()=resolve<bool(*)()>("IsAnyBlockingWindowOpened");
    std::string missing() const {
        if (!module) return "frameworkNotLoaded";
        if (!api || !version || !mainWindow || !blocking) return "frameworkApiUnavailable";
        return {};
    }
};
inline Sample execute(Action action,const json& args,const Epoch& epoch,Deadline end) {
    Api api;
    if (auto reason=api.missing();!reason.empty()) return Sample::failed(reason);
    const auto version=api.version();
    const auto revision=api.api();
    if (!std::isfinite(version) || version<3.0 || version>=4.0 || !revision)
        return Sample::failed("frameworkVersionUnsupported");
    auto* window=api.mainWindow();
    if (!window) return Sample::failed("frameworkWindowUnavailable");
    if (action==Action::frameworkToggle) {
        bool expected=args.at("expected");
        const bool target=args.at("open");
        if (!before(epoch,end) || window!=api.mainWindow() ||
            !window->open.compare_exchange_strong(expected,target))
            return Sample::failed("frameworkStateChanged");
        if (window->open.load()!=target) return Sample::failed("frameworkStateUnconfirmed",true);
    }
    return {json{{"apiVersion",revision},{"version",version},{"open",window->open.load()},
        {"blocksInput",window->blockInput.load()},{"anyBlocking",api.blocking()},
        {"scope","mainWindow"},{"supportsWidgetInspection",false}},nullptr};
}
}
