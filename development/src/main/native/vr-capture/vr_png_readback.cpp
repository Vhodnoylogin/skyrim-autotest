#include "vr_png_readback.h"

#include <cstring>
#include <limits>
#include <utility>

namespace autotest::vr_png
{
namespace
{
constexpr std::uint32_t Channels = 4;
constexpr std::uint32_t MaxDimension = 16384;
constexpr std::uint64_t MaxBytes = 256ULL * 1024 * 1024;

constexpr bool EligibleSize(std::uint32_t width, std::uint32_t height) noexcept
{
    return width && height && width <= MaxDimension && height <= MaxDimension &&
           static_cast<std::uint64_t>(width) * height * Channels <= MaxBytes;
}

static_assert(EligibleSize(16384, 4096));
static_assert(EligibleSize(8192, 8192));
static_assert(!EligibleSize(0, 4096));
static_assert(!EligibleSize(16385, 1));
static_assert(!EligibleSize(8193, 8192));
static_assert(!EligibleSize(16384, 16384));

constexpr bool IsBgra(DXGI_FORMAT format) noexcept
{
    return format == DXGI_FORMAT_B8G8R8A8_UNORM || format == DXGI_FORMAT_B8G8R8A8_UNORM_SRGB;
}

bool Eligible(const D3D11_TEXTURE2D_DESC& description) noexcept
{
    const auto format = description.Format;
    return EligibleSize(description.Width, description.Height) &&
           description.ArraySize == 1 && description.MipLevels == 1 &&
           description.SampleDesc.Count == 1 && description.SampleDesc.Quality == 0 &&
           (IsBgra(format) || format == DXGI_FORMAT_R8G8B8A8_UNORM ||
            format == DXGI_FORMAT_R8G8B8A8_UNORM_SRGB);
}

bool CopyMappedPixels(const D3D11_TEXTURE2D_DESC& description,
                      const D3D11_MAPPED_SUBRESOURCE& mapped,
                      PixelBuffer& output) noexcept
{
    const std::size_t rowBytes = description.Width * Channels;
    const std::size_t rowPitch = mapped.RowPitch;
    if (!mapped.pData || rowPitch < rowBytes ||
        rowPitch > (std::numeric_limits<std::size_t>::max)() / description.Height) {
        return false;
    }

    PixelBuffer frame;
    try {
        frame.rgba.resize(rowBytes * description.Height);
    } catch (...) {
        return false;
    }

    frame.width = description.Width;
    frame.height = description.Height;
    const auto* pixels = static_cast<const std::uint8_t*>(mapped.pData);
    const bool bgra = IsBgra(description.Format);
    for (std::uint32_t y = 0; y < frame.height; ++y) {
        const auto* source = pixels + y * rowPitch;
        auto* destination = frame.rgba.data() + y * rowBytes;
        if (bgra) {
            for (std::size_t x = 0; x < rowBytes; x += Channels) {
                destination[x] = source[x + 2];
                destination[x + 1] = source[x + 1];
                destination[x + 2] = source[x];
                destination[x + 3] = source[x + 3];
            }
        } else {
            std::memcpy(destination, source, rowBytes);
        }
    }

    output = std::move(frame);
    return true;
}
}

bool Readback::Begin(ID3D11DeviceContext* context, ID3D11Texture2D* source) noexcept
{
    Reset();
    if (!context || !source || context->GetType() != D3D11_DEVICE_CONTEXT_IMMEDIATE) {
        return false;
    }

    D3D11_TEXTURE2D_DESC description{};
    source->GetDesc(&description);
    if (!Eligible(description)) {
        return false;
    }

    Microsoft::WRL::ComPtr<ID3D11Device> sourceDevice;
    Microsoft::WRL::ComPtr<ID3D11Device> contextDevice;
    source->GetDevice(sourceDevice.GetAddressOf());
    context->GetDevice(contextDevice.GetAddressOf());
    if (!sourceDevice || sourceDevice.Get() != contextDevice.Get()) {
        return false;
    }

    description.Usage = D3D11_USAGE_STAGING;
    description.BindFlags = 0;
    description.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    description.MiscFlags = 0;
    if (FAILED(sourceDevice->CreateTexture2D(&description, nullptr, staging_.GetAddressOf()))) {
        return false;
    }

    context_ = context;
    context_->CopyResource(staging_.Get(), source);
    return true;
}

ReadResult Readback::Read(ID3D11DeviceContext* context, PixelBuffer& output) noexcept
{
    if (!staging_ || !context || context != context_.Get()) {
        Reset();
        return ReadResult::unavailable;
    }

    D3D11_MAPPED_SUBRESOURCE mapped{};
    const HRESULT result = context->Map(staging_.Get(), 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &mapped);
    if (result == DXGI_ERROR_WAS_STILL_DRAWING) {
        return ReadResult::pending;
    }
    if (FAILED(result)) {
        Reset();
        return ReadResult::unavailable;
    }

    D3D11_TEXTURE2D_DESC description{};
    staging_->GetDesc(&description);
    const bool copied = CopyMappedPixels(description, mapped, output);
    context->Unmap(staging_.Get(), 0);
    Reset();
    return copied ? ReadResult::ready : ReadResult::unavailable;
}

void Readback::Reset() noexcept
{
    staging_.Reset();
    context_.Reset();
}
}
