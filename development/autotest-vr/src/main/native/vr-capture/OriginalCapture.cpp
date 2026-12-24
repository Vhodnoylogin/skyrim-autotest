// Optional Skyrim VR renderer backend for the DevBench capture extension.
#include "DevBenchAPI.h"
#include "OriginalCaptureContract.h"
#include "VrPng.h"
#include "vr_png_readback.h"

#include <RE/R/Renderer.h>
#include <RE/S/State.h>
#include <Windows.h>
#include <detours.h>

#include <atomic>
#include <memory>
#include <mutex>

namespace
{
using namespace autotest::vr_png;
using Microsoft::WRL::ComPtr;

constexpr REL::Version SkseVrRuntime{1, 4, 15, 1};
constexpr auto GameRuntime = SKSE::RUNTIME_VR_1_4_15;
constexpr auto InterfaceAddressId = 79947;
constexpr auto InterfaceRva = 0x00f1b750;
using DrawInterface = void (*)(std::int64_t);

struct Capture
{
    Request request;
    PixelBuffer pixels;
};

DrawInterface original{};
DevBenchAPI::IDevBenchInterface001* host{};
std::atomic<bool> registered{};
std::mutex pendingMutex;
std::unique_ptr<Capture> pending;
bool writing{};
FrameBoundary boundary;
Readback readback;

void Report(const Capture& capture, const char* error) noexcept
{
    try {
        const auto json = Completion(capture.request, error, capture.pixels.width, capture.pixels.height).dump();
        host->EmitEvent("capture.ready", json.c_str());
    } catch (...) {
        OutputDebugStringA("AutotestVRPNG: capture event publication failed.\n");
    }
}

void FinishWrite(const Capture& capture, const char* error)
{
    Report(capture, error);
    const std::lock_guard lock(pendingMutex);
    writing = false;
}

void CALLBACK Encode(PTP_CALLBACK_INSTANCE, void* data)
{
    std::unique_ptr<Capture> capture(static_cast<Capture*>(data));
    const auto& request = capture->request;
    const auto& image = capture->pixels;
    const bool saved = WritePng(request.output, image.width, image.height, image.rgba, request.deadline);
    const auto* error = Clock::now() >= request.deadline ? "capture_deadline_expired" :
                        saved ? nullptr : "png_publication_failed";
    FinishWrite(*capture, error);
}

ComPtr<ID3D11Texture2D> Framebuffer(const RE::BSGraphics::RenderTargetData& slot)
{
    if (slot.texture) {
        return ComPtr<ID3D11Texture2D>(reinterpret_cast<ID3D11Texture2D*>(slot.texture));
    }

    ComPtr<ID3D11Resource> resource;
    if (slot.SRV) {
        reinterpret_cast<ID3D11ShaderResourceView*>(slot.SRV)->GetResource(&resource);
    } else if (slot.RTV) {
        reinterpret_cast<ID3D11RenderTargetView*>(slot.RTV)->GetResource(&resource);
    }
    ComPtr<ID3D11Texture2D> texture;
    if (resource) {
        resource.As(&texture);
    }
    return texture;
}

void BeforeInterface()
{
    auto* graphics = RE::BSGraphics::State::GetSingleton();
    if (!graphics) {
        return;
    }
    const auto frame = graphics->GetFrameCount();
    std::unique_lock lock(pendingMutex);
    if (!boundary.Enter(GetCurrentThreadId(), frame) || !pending) {
        return;
    }
    const char* error = nullptr;
    auto* renderer = RE::BSGraphics::Renderer::GetSingleton();
    if (Clock::now() >= pending->request.deadline) {
        error = "capture_deadline_expired";
    } else if (!renderer) {
        error = "renderer_unavailable";
    } else {
        const auto& data = renderer->GetRuntimeData();
        auto* context = reinterpret_cast<ID3D11DeviceContext*>(data.context);
        if (!pending->request.frame) {
            auto texture = Framebuffer(data.renderTargets[RE::RENDER_TARGETS::kFRAMEBUFFER]);
            if (readback.Begin(context, texture.Get())) {
                pending->request.frame = frame;
                return;
            }
            error = "pre_interface_framebuffer_unavailable";
        } else {
            const auto status = readback.Read(context, pending->pixels);
            if (status == ReadResult::pending) {
                return;
            }
            if (status != ReadResult::ready) {
                error = "framebuffer_readback_failed";
            }
        }
    }
    readback.Reset();
    auto capture = std::move(pending);
    if (error) {
        lock.unlock();
        Report(*capture, error);
        return;
    }
    writing = true;
    lock.unlock();
    // The callback may complete before TrySubmitThreadpoolCallback returns.
    auto* work = capture.release();
    if (!TrySubmitThreadpoolCallback(Encode, work, nullptr)) {
        capture.reset(work);
        FinishWrite(*capture, "png_worker_unavailable");
    }
}

void InterfaceHook(std::int64_t argument)
{
    try {
        if (registered.load(std::memory_order_acquire)) {
            BeforeInterface();
        }
    } catch (...) {
        OutputDebugStringA("AutotestVRPNG: framebuffer readback error.\n");
    }
    original(argument);
}

void Queue(void*, const char* payload, void* sink, DevBenchAPI::WriteFn write)
{
    const char* reply = R"({"error":"Invalid strict original VR PNG request"})";
    try {
        const auto now = Clock::now();
        if (registered.load(std::memory_order_acquire) && payload) {
            if (auto request = Parse(Json::parse(payload), now)) {
                auto capture = std::make_unique<Capture>();
                capture->request = std::move(*request);
                const std::lock_guard lock(pendingMutex);
                if (pending && !pending->request.frame && Clock::now() >= pending->request.deadline) {
                    pending.reset();
                }
                if (!pending && !writing) {
                    pending = std::move(capture);
                    reply = R"({"queued":true})";
                } else {
                    reply = R"({"error":"Original VR PNG provider is busy"})";
                }
            }
        }
    } catch (...) {
        // The host always receives exactly one response for this request.
    }
    write(sink, reply);
}

bool Attach()
{
    if (GetModuleHandleW(L"CommunityShaders.dll") || GetModuleHandleW(L"OpenShaders.dll")) {
        return false;
    }
    const auto address = REL::ID(InterfaceAddressId).address();
    const auto image = GetModuleHandleW(nullptr);
    MEMORY_BASIC_INFORMATION memory{};
    if (address != reinterpret_cast<std::uintptr_t>(image) + InterfaceRva ||
        !VirtualQuery(reinterpret_cast<const void*>(address), &memory, sizeof(memory)) ||
        memory.AllocationBase != image || memory.State != MEM_COMMIT || memory.Type != MEM_IMAGE ||
        (memory.Protect & (PAGE_GUARD | PAGE_NOACCESS)) ||
        !(memory.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY))) {
        return false;
    }

    HMODULE pinned{};
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                            reinterpret_cast<LPCWSTR>(&registered), &pinned)) {
        return false;
    }
    original = reinterpret_cast<DrawInterface>(address);
    if (DetourTransactionBegin() != NO_ERROR) {
        return false;
    }
    if (DetourUpdateThread(GetCurrentThread()) != NO_ERROR ||
        DetourAttach(reinterpret_cast<PVOID*>(&original), reinterpret_cast<PVOID>(InterfaceHook)) != NO_ERROR) {
        DetourTransactionAbort();
        return false;
    }
    return DetourTransactionCommit() == NO_ERROR;
}

void OnMessage(SKSE::MessagingInterface::Message* message)
{
    if (!message || message->type != SKSE::MessagingInterface::kPostPostLoad) {
        return;
    }
    try {
        host = DevBenchAPI::GetDevBenchInterface001();
        if (host && host->GetBuildNumber() >= 13900 && Attach() &&
            host->RegisterToolExtension("capture", Provider, Descriptor, Queue, nullptr)) {
            registered.store(true, std::memory_order_release);
            return;
        }
    } catch (...) {
        // A missing host, unsafe hook or incompatible provider leaves capture unavailable.
    }
    OutputDebugStringA("AutotestVRPNG: strict VR provider is unavailable.\n");
}
}

SKSE_EXPORT constinit SKSE::PluginDeclaration SKSEPlugin_Version({
    .Version = {1, 0, 0, 0},
    .Name = "AutotestVRPNG",
    .Author = "Skyrim Autotest",
    .StructCompatibility = SKSE::StructCompatibility::Independent,
    .RuntimeCompatibility = {GameRuntime}
});

SKSEPluginQuery(const SKSE::QueryInterface* skse, SKSE::PluginInfo* info)
{
    if (!skse || !info || skse->IsEditor() || skse->RuntimeVersion() != SkseVrRuntime) {
        return false;
    }
    info->infoVersion = SKSE::PluginInfo::kVersion;
    info->name = SKSEPlugin_Version.GetName().data();
    info->version = SKSEPlugin_Version.GetVersion().pack();
    return true;
}

SKSEPluginLoad(const SKSE::LoadInterface* load)
{
    try {
        if (!load || load->IsEditor() || load->RuntimeVersion() != SkseVrRuntime ||
            !REL::Module::IsVR() || REL::Module::get().version() != GameRuntime) {
            return false;
        }
        SKSE::Init(load);
        const auto* messaging = SKSE::GetMessagingInterface();
        return messaging && messaging->RegisterListener(OnMessage);
    } catch (...) {
        return false;
    }
}
