#pragma once

#include <d3d11.h>
#include <wrl/client.h>

#include <cstdint>
#include <vector>

namespace autotest::vr_png
{
struct PixelBuffer
{
    std::uint32_t width{};
    std::uint32_t height{};
    std::vector<std::uint8_t> rgba;
};

enum class ReadResult
{
    pending,
    ready,
    unavailable
};

// All calls belong to the render thread and use the same immediate context.
// Begin replaces a previous readback. Read changes its output only on success.
class Readback
{
public:
    Readback() = default;
    Readback(const Readback&) = delete;
    Readback& operator=(const Readback&) = delete;

    bool Begin(ID3D11DeviceContext*, ID3D11Texture2D*) noexcept;
    ReadResult Read(ID3D11DeviceContext*, PixelBuffer&) noexcept;
    void Reset() noexcept;

private:
    Microsoft::WRL::ComPtr<ID3D11DeviceContext> context_;
    Microsoft::WRL::ComPtr<ID3D11Texture2D> staging_;
};
}
