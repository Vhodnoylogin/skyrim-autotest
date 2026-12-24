#include "vr_png_readback.h"

#include <utility>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <thread>

using Microsoft::WRL::ComPtr;
using autotest::vr_png::PixelBuffer;
using autotest::vr_png::Readback;
using autotest::vr_png::ReadResult;

namespace
{
constexpr UINT Width = 37;
constexpr UINT Height = 19;
constexpr UINT RowBytes = Width * 4;

void Require(bool condition, const char* failure)
{
    if (!condition) {
        std::cerr << failure << '\n';
        std::exit(EXIT_FAILURE);
    }
}

struct WarpDevice
{
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
};

WarpDevice MakeWarpDevice()
{
    WarpDevice result;
    Require(SUCCEEDED(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_WARP, nullptr,
                    D3D11_CREATE_DEVICE_BGRA_SUPPORT, nullptr, 0, D3D11_SDK_VERSION,
                    result.device.GetAddressOf(), nullptr, result.context.GetAddressOf())),
            "Failed to initialize D3D11 WARP");
    return result;
}

D3D11_TEXTURE2D_DESC Describe(DXGI_FORMAT format)
{
    D3D11_TEXTURE2D_DESC description{};
    description.Width = Width;
    description.Height = Height;
    description.MipLevels = 1;
    description.ArraySize = 1;
    description.Format = format;
    description.SampleDesc.Count = 1;
    description.Usage = D3D11_USAGE_DEFAULT;
    description.BindFlags = D3D11_BIND_RENDER_TARGET;
    return description;
}

ComPtr<ID3D11Texture2D> MakeTexture(ID3D11Device* device, const D3D11_TEXTURE2D_DESC& description)
{
    ComPtr<ID3D11Texture2D> result;
    Require(SUCCEEDED(device->CreateTexture2D(&description, nullptr, result.GetAddressOf())),
            "Failed to allocate D3D11 test texture");
    return result;
}

PixelBuffer Pattern()
{
    PixelBuffer pattern{Width, Height, std::vector<std::uint8_t>(RowBytes * Height)};
    for (UINT y = 0; y < Height; ++y) {
        for (UINT x = 0; x < Width; ++x) {
            const std::size_t offset = (y * Width + x) * 4;
            pattern.rgba[offset] = static_cast<std::uint8_t>(13 + x * 5 + y * 17);
            pattern.rgba[offset + 1] = static_cast<std::uint8_t>(1 + x * 3 + y * 5);
            pattern.rgba[offset + 2] = static_cast<std::uint8_t>(127 + x * 7 + y * 13);
            pattern.rgba[offset + 3] = static_cast<std::uint8_t>(251 - x * 11 - y);
        }
    }
    return pattern;
}

PixelBuffer ReadFrame(Readback& readback, ID3D11DeviceContext* context, unsigned& pending)
{
    PixelBuffer output;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
    do {
        const auto result = readback.Read(context, output);
        if (result == ReadResult::ready) {
            return output;
        }
        Require(result == ReadResult::pending, "Queued frame unexpectedly unavailable");
        Require(output.rgba.empty(), "Pending poll changed output");
        ++pending;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    } while (std::chrono::steady_clock::now() < deadline);
    Require(false, "WARP readback timed out");
    return {};
}

UINT ObserveRowPitch(const WarpDevice& warp, ID3D11Texture2D* source, DXGI_FORMAT format)
{
    auto description = Describe(format);
    description.Usage = D3D11_USAGE_STAGING;
    description.BindFlags = 0;
    description.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    const auto staging = MakeTexture(warp.device.Get(), description);
    warp.context->CopyResource(staging.Get(), source);
    D3D11_MAPPED_SUBRESOURCE mapped{};
    Require(SUCCEEDED(warp.context->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &mapped)),
            "WARP pitch control failed");
    warp.context->Unmap(staging.Get(), 0);
    return mapped.RowPitch;
}

void TestSnapshot(const WarpDevice& warp, DXGI_FORMAT format, bool bgra)
{
    const auto expected = Pattern();
    auto upload = expected.rgba;
    if (bgra) {
        for (std::size_t x = 0; x < upload.size(); x += 4) {
            std::swap(upload[x], upload[x + 2]);
        }
    }

    const auto source = MakeTexture(warp.device.Get(), Describe(format));
    ComPtr<ID3D11RenderTargetView> view;
    Require(SUCCEEDED(warp.device->CreateRenderTargetView(source.Get(), nullptr, view.GetAddressOf())),
            "Failed to create render target view");
    warp.context->UpdateSubresource(source.Get(), 0, nullptr, upload.data(), RowBytes, 0);

    Readback readback;
    Require(readback.Begin(warp.context.Get(), source.Get()), "Supported texture failed Begin");

    const FLOAT simulatedHud[] = {1.0f, 0.0f, 1.0f, 1.0f};
    warp.context->ClearRenderTargetView(view.Get(), simulatedHud);
    warp.context->Flush();

    unsigned pending = 0;
    const auto snapshot = ReadFrame(readback, warp.context.Get(), pending);
    Require(snapshot.width == Width && snapshot.height == Height, "Frame dimensions changed");
    Require(snapshot.rgba == expected.rgba, "Scene data changed across channels, rows or HUD clear");

    Require(readback.Begin(warp.context.Get(), source.Get()), "Second capture failed Begin");
    warp.context->Flush();
    const auto hud = ReadFrame(readback, warp.context.Get(), pending);
    std::vector<std::uint8_t> expectedHud;
    expectedHud.reserve(expected.rgba.size());
    for (UINT pixel = 0; pixel < Width * Height; ++pixel) {
        expectedHud.insert(expectedHud.end(), {255, 0, 255, 255});
    }
    Require(hud.rgba == expectedHud, "Expected simulated HUD missing from actual render target");

    const UINT pitch = ObserveRowPitch(warp, source.Get(), format);
    Require(pitch >= RowBytes, "WARP reported invalid pitch");
    std::cout << "PASS complete pre-HUD and post-HUD frame format=" << format
              << " width=" << Width << " height=" << Height << " rowBytes=" << RowBytes
              << " rowPitch=" << pitch << " pendingPolls=" << pending << '\n';
}

void TestRefusals(const WarpDevice& warp, const WarpDevice& other)
{
    auto description = Describe(DXGI_FORMAT_R8G8B8A8_UNORM);
    const auto source = MakeTexture(warp.device.Get(), description);
    const auto floating = MakeTexture(warp.device.Get(), Describe(DXGI_FORMAT_R16G16B16A16_FLOAT));
    description.ArraySize = 2;
    const auto array = MakeTexture(warp.device.Get(), description);
    description.ArraySize = 1;
    description.MipLevels = 2;
    const auto mipped = MakeTexture(warp.device.Get(), description);
    description.MipLevels = 1;
    description.SampleDesc.Count = 4;
    const auto msaa = MakeTexture(warp.device.Get(), description);
    ComPtr<ID3D11DeviceContext> deferred;
    Require(SUCCEEDED(warp.device->CreateDeferredContext(0, deferred.GetAddressOf())),
            "Failed to create mismatched deferred context");

    Readback readback;
    Require(!readback.Begin(nullptr, source.Get()), "Null context accepted");
    Require(!readback.Begin(warp.context.Get(), nullptr), "Null source accepted");
    Require(!readback.Begin(warp.context.Get(), floating.Get()), "Floating point texture accepted");
    Require(!readback.Begin(warp.context.Get(), array.Get()), "Texture array accepted");
    Require(!readback.Begin(warp.context.Get(), mipped.Get()), "Mipped texture accepted");
    Require(!readback.Begin(warp.context.Get(), msaa.Get()), "MSAA texture accepted");
    Require(!readback.Begin(deferred.Get(), source.Get()), "Deferred context accepted");
    Require(!readback.Begin(other.context.Get(), source.Get()), "Separate device accepted at Begin");

    PixelBuffer untouched{51, 53, {1, 2, 3}};
    Require(readback.Begin(warp.context.Get(), source.Get()), "Valid setup failed before context-refusal test");
    Require(readback.Read(other.context.Get(), untouched) == ReadResult::unavailable,
            "Context substitution accepted at Read");
    Require(readback.Read(warp.context.Get(), untouched) == ReadResult::unavailable,
            "Stale resource survived context substitution");

    Require(readback.Begin(warp.context.Get(), source.Get()), "Valid setup failed before reset");
    readback.Reset();
    readback.Reset();
    Require(readback.Read(warp.context.Get(), untouched) == ReadResult::unavailable, "Reset did not clear staging");
    Require(readback.Begin(warp.context.Get(), source.Get()), "Valid setup failed before rejected replacement");
    Require(!readback.Begin(warp.context.Get(), array.Get()), "Invalid replacement accepted");
    Require(readback.Read(warp.context.Get(), untouched) == ReadResult::unavailable,
            "Stale resource survived invalid replacement");
    Require(untouched.width == 51 && untouched.height == 53 &&
            untouched.rgba == std::vector<std::uint8_t>{1, 2, 3}, "Unavailable read changed output");

    std::cout << "PASS format/array/mips/MSAA, null/deferred/foreign context and repeat/reset refusals\n";
}
}

int main()
{
    const auto warp = MakeWarpDevice();
    const auto other = MakeWarpDevice();
    TestSnapshot(warp, DXGI_FORMAT_R8G8B8A8_UNORM, false);
    TestSnapshot(warp, DXGI_FORMAT_R8G8B8A8_UNORM_SRGB, false);
    TestSnapshot(warp, DXGI_FORMAT_B8G8R8A8_UNORM, true);
    TestSnapshot(warp, DXGI_FORMAT_B8G8R8A8_UNORM_SRGB, true);
    TestRefusals(warp, other);
}
