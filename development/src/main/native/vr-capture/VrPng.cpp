#include "VrPng.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <Shlwapi.h>
#include <wincodec.h>
#include <wrl/client.h>

#include <string>
#include <vector>

namespace autotest::vr_png
{
    namespace
    {
        using Microsoft::WRL::ComPtr;
        using Clock = std::chrono::steady_clock;

        constexpr std::uint32_t maxEdge = 16'384;
        constexpr std::uint64_t maxBytes = 256 * 1024 * 1024;

        class Apartment
        {
        public:
            Apartment() noexcept = default;
            Apartment(const Apartment&) = delete;
            Apartment& operator=(const Apartment&) = delete;

            ~Apartment()
            {
                if (SUCCEEDED(status_)) {
                    CoUninitialize();
                }
            }

            [[nodiscard]] bool ready() const noexcept
            {
                return SUCCEEDED(status_) || status_ == RPC_E_CHANGED_MODE;
            }

        private:
            HRESULT status_ = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
        };

        class TemporaryFile
        {
        public:
            explicit TemporaryFile(std::filesystem::path path) : path_(std::move(path)) {}
            TemporaryFile(const TemporaryFile&) = delete;
            TemporaryFile& operator=(const TemporaryFile&) = delete;

            ~TemporaryFile()
            {
                if (owned_) {
                    DeleteFileW(path_.c_str());
                }
            }

            [[nodiscard]] bool create(IStream** stream) noexcept
            {
                const HRESULT status = SHCreateStreamOnFileEx(
                    path_.c_str(),
                    STGM_READWRITE | STGM_SHARE_EXCLUSIVE | STGM_FAILIFTHERE,
                    FILE_ATTRIBUTE_NORMAL, TRUE, nullptr, stream);
                owned_ = SUCCEEDED(status);
                return owned_;
            }

            [[nodiscard]] bool publish(const std::filesystem::path& output, Clock::time_point deadline) noexcept
            {
                WIN32_FILE_ATTRIBUTE_DATA details{};
                // Match the executor's bounded original PNG reader.
                constexpr DWORD maxEncodedBytes = 32 * 1024 * 1024;
                if (!owned_ || !GetFileAttributesExW(path_.c_str(), GetFileExInfoStandard, &details) ||
                    details.nFileSizeHigh || !details.nFileSizeLow || details.nFileSizeLow > maxEncodedBytes) {
                    return false;
                }
                if (Clock::now() >= deadline || !MoveFileExW(path_.c_str(), output.c_str(), 0)) {
                    return false;
                }
                owned_ = false;
                return true;
            }

        private:
            std::filesystem::path path_;
            bool owned_ = false;
        };

        [[nodiscard]] bool Encode(
            TemporaryFile& temporary,
            UINT width,
            UINT height,
            std::span<const std::uint8_t> rgba,
            Clock::time_point deadline)
        {
            ComPtr<IStream> stream;
            ComPtr<IWICBitmapEncoder> encoder;
            ComPtr<IWICBitmapFrameEncode> frame;
            ComPtr<IPropertyBag2> options;
            WICPixelFormatGUID format = GUID_WICPixelFormat32bppBGRA;
            if (Clock::now() >= deadline ||
                !temporary.create(stream.GetAddressOf()) ||
                FAILED(CoCreateInstance(CLSID_WICPngEncoder, nullptr, CLSCTX_INPROC_SERVER,
                    IID_PPV_ARGS(encoder.GetAddressOf()))) ||
                FAILED(encoder->Initialize(stream.Get(), WICBitmapEncoderNoCache)) ||
                FAILED(encoder->CreateNewFrame(frame.GetAddressOf(), options.GetAddressOf())) ||
                FAILED(frame->Initialize(options.Get())) ||
                FAILED(frame->SetSize(width, height)) ||
                FAILED(frame->SetPixelFormat(&format)) ||
                !IsEqualGUID(format, GUID_WICPixelFormat32bppBGRA)) {
                return false;
            }

            const UINT stride = width * 4;
            std::vector<std::uint8_t> bgra(stride);
            for (UINT y = 0; y < height; ++y) {
                if (Clock::now() >= deadline) {
                    return false;
                }
                const auto source = rgba.subspan(static_cast<std::size_t>(y) * stride, stride);
                for (UINT offset = 0; offset < stride; offset += 4) {
                    bgra[offset] = source[offset + 2];
                    bgra[offset + 1] = source[offset + 1];
                    bgra[offset + 2] = source[offset];
                    bgra[offset + 3] = source[offset + 3];
                }
                if (FAILED(frame->WritePixels(1, stride, stride, bgra.data()))) {
                    return false;
                }
            }

            return Clock::now() < deadline &&
                   SUCCEEDED(frame->Commit()) &&
                   SUCCEEDED(encoder->Commit()) &&
                   SUCCEEDED(stream->Commit(STGC_DEFAULT));
        }
    }

    bool WritePng(
        const std::filesystem::path& output,
        std::uint32_t width,
        std::uint32_t height,
        std::span<const std::uint8_t> rgba,
        Clock::time_point deadline) noexcept
    {
        const std::uint64_t size = static_cast<std::uint64_t>(width) * height;
        if (width == 0 || height == 0 || width > maxEdge || height > maxEdge ||
            size > maxBytes / 4 || rgba.size() != size * 4 || Clock::now() >= deadline) {
            return false;
        }

        try {
            const auto filename = output.filename();
            if (!output.is_absolute() || filename.empty() || filename == L"." || filename == L".." ||
                output.native().find(L'\0') != std::wstring::npos ||
                filename.native().find(L':') != std::wstring::npos) {
                return false;
            }

            const Apartment apartment;
            GUID guid{};
            wchar_t suffix[40]{};
            if (!apartment.ready() || FAILED(CoCreateGuid(&guid)) ||
                StringFromGUID2(guid, suffix, static_cast<int>(std::size(suffix))) == 0) {
                return false;
            }
            const auto uniqueName = std::wstring(L".autotest-vr-") + suffix + L".tmp";
            TemporaryFile temporary(output.parent_path() / uniqueName);
            return Encode(temporary, width, height, rgba, deadline) && temporary.publish(output, deadline);
        } catch (...) {
            return false;
        }
    }
}
