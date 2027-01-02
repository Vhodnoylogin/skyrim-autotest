#include "VrPng.h"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <Windows.h>
#include <wincodec.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <thread>

namespace
{
    using autotest::vr_png::WritePng;
    using Microsoft::WRL::ComPtr;
    namespace fs = std::filesystem;
    using Clock = std::chrono::steady_clock;
    using namespace std::chrono_literals;

    constexpr std::array<std::uint8_t, 16> rgba{
        0xAB, 0x24, 0x13, 0xFF, 0x11, 0x45, 0xA8, 0x40,
        0x00, 0x81, 0x05, 0x00, 0xAB, 0xCD, 0x01, 0x80};

    void Check(bool condition, const char* reason)
    {
        if (!condition) {
            throw std::runtime_error(reason);
        }
    }

    void CheckHresult(HRESULT status, const char* reason)
    {
        if (FAILED(status)) {
            std::cerr << reason << " (HRESULT 0x" << std::hex << static_cast<unsigned>(status) << ")\n";
            throw std::runtime_error(reason);
        }
    }

    struct Apartment
    {
        Apartment()
        {
            CheckHresult(CoInitializeEx(nullptr, COINIT_MULTITHREADED), "COM MTA unavailable");
        }

        ~Apartment()
        {
            CoUninitialize();
        }
    };

    void VerifyPng(const fs::path& path)
    {
        constexpr std::array<unsigned char, 8> signature{137, 80, 78, 71, 13, 10, 26, 10};
        {
            std::ifstream png(path, std::ios::binary);
            std::array<unsigned char, 8> contents{};
            png.read(reinterpret_cast<char*>(contents.data()), contents.size());
            Check(contents == signature, "incorrect PNG signature");
        }

        const Apartment apartment;
        ComPtr<IWICImagingFactory> factory;
        ComPtr<IWICBitmapDecoder> decoder;
        ComPtr<IWICBitmapFrameDecode> frame;
        ComPtr<IWICFormatConverter> converter;
        CheckHresult(CoCreateInstance(CLSID_WICImagingFactory, nullptr, CLSCTX_INPROC_SERVER,
            IID_PPV_ARGS(factory.GetAddressOf())), "WIC factory creation failed");
        CheckHresult(factory->CreateDecoderFromFilename(path.c_str(), nullptr, GENERIC_READ,
            WICDecodeMetadataCacheOnLoad, decoder.GetAddressOf()), "WIC decode failed");
        CheckHresult(decoder->GetFrame(0, frame.GetAddressOf()), "WIC decode frame failed");
        UINT width = 0;
        UINT height = 0;
        CheckHresult(frame->GetSize(&width, &height), "WIC decode dimensions failed");
        Check(width == 2 && height == 2, "unexpected PNG dimensions");
        CheckHresult(factory->CreateFormatConverter(converter.GetAddressOf()), "WIC converter creation failed");
        CheckHresult(converter->Initialize(frame.Get(), GUID_WICPixelFormat32bppRGBA, WICBitmapDitherTypeNone,
            nullptr, 0.0, WICBitmapPaletteTypeCustom), "RGBA format conversion failed");
        std::array<std::uint8_t, 16> decoded{};
        CheckHresult(converter->CopyPixels(nullptr, 8, static_cast<UINT>(decoded.size()), decoded.data()),
            "WIC RGBA readback failed");
        Check(decoded == rgba, "decoded pixels or alpha differ from input");
    }

    void VerifyFileUnlocked(const fs::path& path)
    {
        const HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, 0, nullptr, OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL, nullptr);
        Check(file != INVALID_HANDLE_VALUE, "writer retained an open handle after publish");
        Check(CloseHandle(file), "exclusive verification handle failed to close");
    }

    void TestPng(const fs::path& root)
    {
        const auto candidate = root / L"candidate.png";
        const auto attempts = Clock::now() + 30s;
        Check(!WritePng(candidate, 0, 2, rgba, attempts), "zero width admitted");
        Check(!WritePng(candidate, 16'385, 1, rgba, attempts), "excess edge admitted");
        Check(!WritePng(candidate, 16'384, 16'384, rgba, attempts), "excess buffer admitted");
        Check(!WritePng(candidate, 2, 2, std::span(rgba).first(15), attempts), "short buffer admitted");
        Check(!WritePng(candidate, 2, 2, rgba, Clock::now() - 1s), "expired request published");
        Check(!WritePng(candidate, 2, 2, rgba, Clock::now()), "elapsed deadline published");
        Check(!fs::exists(candidate) && fs::is_empty(root), "invalid request left a file");
        Check(!WritePng(root / L"missing" / L"output.png", 2, 2, rgba, attempts),
            "missing output parent admitted");
        Check(!WritePng(root / L"other.png:stream", 2, 2, rgba, attempts),
            "alternate data stream admitted");
        Check(!WritePng(L"relative.png", 2, 2, rgba, attempts), "relative path admitted");
        Check(fs::is_empty(root), "failed create changed the test directory");

        std::ofstream(candidate, std::ios::binary) << "KEEP-ME";
        Check(!WritePng(candidate, 2, 2, rgba, attempts), "existing output replaced");
        {
            std::ifstream existing(candidate, std::ios::binary);
            const std::string contents{std::istreambuf_iterator<char>(existing), {}};
            Check(contents == "KEEP-ME", "existing bytes changed");
        }
        Check(fs::remove(candidate), "test could not remove sentinel");
        fs::create_directory(candidate);
        Check(!WritePng(candidate, 2, 2, rgba, attempts), "existing output directory admitted");
        Check(fs::is_directory(candidate) && fs::is_empty(candidate), "output directory modified");
        Check(fs::remove(candidate), "test could not remove sentinel directory");
        Check(fs::is_empty(root), "failed rename left a temporary file");

        const auto published = root / L"published.png";
        Check(WritePng(published, 2, 2, rgba, attempts), "valid PNG was not published");
        VerifyFileUnlocked(published);
        VerifyPng(published);

        bool first = false;
        bool second = false;
        const auto contested = root / L"contested.png";
        std::jthread workerA([&] { first = WritePng(contested, 2, 2, rgba, attempts); });
        std::jthread workerB([&] { second = WritePng(contested, 2, 2, rgba, attempts); });
        workerA.join();
        workerB.join();
        Check(first != second, "concurrent publication did not select exactly one winner");
        VerifyFileUnlocked(contested);
        VerifyPng(contested);

        Check(std::ranges::distance(fs::directory_iterator(root), fs::directory_iterator{}) == 2,
            "unexpected output or leaked temporary file");
    }
}

int wmain(int argc, wchar_t** argv)
{
    try {
        Check(argc == 2, "provide an absolute fresh scratch directory");
        const fs::path root(argv[1]);
        Check(root.is_absolute() && fs::create_directory(root), "test directory was not created");
        TestPng(root);
        std::cout << "PASS: WIC PNG signature, exact 2x2 RGBA, closed handles, bounds, deadline, no overwrite, exclusive concurrent publication and cleanup\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << '\n';
        return 1;
    }
}
