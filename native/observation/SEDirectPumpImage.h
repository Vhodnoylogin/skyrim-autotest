#pragma once

#include <Windows.h>
#include <Psapi.h>
#include <wincrypt.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string_view>

namespace autotest::observation {

struct SEDirectPumpImage {
    using Peek = BOOL (WINAPI*)(LPMSG, HWND, UINT, UINT, UINT);

    HMODULE module = nullptr;
    PVOID volatile* slot = nullptr;
    Peek original = nullptr;

    static const SEDirectPumpImage& Get() noexcept
    {
        static const auto image = Inspect();
        return image;
    }

    bool Ready() const noexcept
    {
        MODULEINFO mapped{};
        if (!module || !original || module != GetModuleHandleW(nullptr) ||
            !K32GetModuleInformation(GetCurrentProcess(), module, &mapped, sizeof(mapped)) ||
            mapped.lpBaseOfDll != module || mapped.SizeOfImage != imageBytes) {
            return false;
        }
        if (slot != reinterpret_cast<PVOID volatile*>(Address(slotRva)) ||
            reinterpret_cast<std::uintptr_t>(slot) % alignof(PVOID) != 0 ||
            !MappedSpan(slotRva, sizeof(PVOID), true)) {
            return false;
        }

        // These immutable PE spans exclude the loader-resolved IAT entry.
        // The caller must separately compare and own that entry when arming.
        return Matches(0x3C, ntHeaderOffset) && Matches(0x180, amd64PeSignature) &&
               Matches(0x2070474, user32Descriptor) && Matches(0x207213A, user32Name) &&
               Matches(0x2071068, peekNameThunk) && Matches(0x207206A, peekHintAndName) &&
               Matches(0x651397, firstCall) && Matches(0x6513CC, secondCall);
    }

    std::uintptr_t CallerRva(const void* caller) const noexcept
    {
        const auto address = reinterpret_cast<std::uintptr_t>(caller);
        const auto base = reinterpret_cast<std::uintptr_t>(module);
        if (!module || address < base || address - base >= imageBytes) {
            return 0;
        }
        return address - base;
    }

private:
    static constexpr DWORD imageBytes = 0x03929000;
    static constexpr LONGLONG fileBytes = 37910440;
    static constexpr std::uintptr_t slotRva = 0x17C8988;
    static constexpr std::array<BYTE, 32> fileSha256{
        0x84, 0x6E, 0xFC, 0xCF, 0x0C, 0x13, 0x74, 0xD7, 0x1F, 0x89, 0x29, 0x07, 0xF4, 0x65, 0x49, 0x56,
        0x0F, 0x2F, 0xCB, 0x0A, 0x75, 0xCB, 0x87, 0xA3, 0xEE, 0xD4, 0x38, 0xBA, 0xA0, 0xF1, 0x40, 0x2F,
    };
    static constexpr std::array<BYTE, 4> ntHeaderOffset{0x80, 0x01, 0x00, 0x00};
    static constexpr std::array<BYTE, 6> amd64PeSignature{'P', 'E', 0, 0, 0x64, 0x86};
    static constexpr std::array<BYTE, 20> user32Descriptor{
        0x38, 0x0F, 0x07, 0x02, 0, 0, 0, 0, 0, 0, 0, 0, 0x3A, 0x21, 0x07, 0x02, 0x58, 0x88, 0x7C, 0x01,
    };
    static constexpr std::array<BYTE, 11> user32Name{'U', 'S', 'E', 'R', '3', '2', '.', 'd', 'l', 'l', 0};
    static constexpr std::array<BYTE, 8> peekNameThunk{0x6A, 0x20, 0x07, 0x02, 0, 0, 0, 0};
    static constexpr std::array<BYTE, 15> peekHintAndName{
        0xAA, 0x02, 'P', 'e', 'e', 'k', 'M', 'e', 's', 's', 'a', 'g', 'e', 'A', 0,
    };
    static constexpr std::array<BYTE, 6> firstCall{0xFF, 0x15, 0xEB, 0x75, 0x17, 0x01};
    static constexpr std::array<BYTE, 6> secondCall{0xFF, 0x15, 0xB6, 0x75, 0x17, 0x01};

    static SEDirectPumpImage Inspect() noexcept
    {
        static_assert(sizeof(PVOID) == 8, "The pinned Skyrim SE image is x64");
        SEDirectPumpImage image;
        image.module = GetModuleHandleW(nullptr);
        if (!image.module) {
            return {};
        }
        image.slot = reinterpret_cast<PVOID volatile*>(image.Address(slotRva));
        image.original = SystemPeek();
        if (!image.Ready() || !ExactDiskFile(image.module)) {
            return {};
        }
        Peek target = nullptr;
        SIZE_T read = 0;
        if (!image.Ready() ||
            !ReadProcessMemory(GetCurrentProcess(), image.Address(slotRva), &target, sizeof(target), &read) ||
            read != sizeof(target) || target != image.original) {
            return {};
        }
        return image;
    }

    static Peek SystemPeek() noexcept
    {
        constexpr std::wstring_view suffix = L"\\USER32.dll";
        std::array<wchar_t, MAX_PATH> path{};
        const auto length = GetSystemDirectoryW(path.data(), static_cast<UINT>(path.size()));
        if (!length || length + suffix.size() >= path.size()) {
            return nullptr;
        }
        suffix.copy(path.data() + length, suffix.size());
        const auto user32 = GetModuleHandleW(path.data());
        return user32 ? reinterpret_cast<Peek>(GetProcAddress(user32, "PeekMessageA")) : nullptr;
    }

    static bool ExactDiskFile(HMODULE module) noexcept
    {
        std::array<wchar_t, 32768> path;
        const auto length = GetModuleFileNameW(module, path.data(), static_cast<DWORD>(path.size()));
        if (!length || length >= path.size()) {
            return false;
        }
        const auto handle = CreateFileW(path.data(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                        FILE_FLAG_SEQUENTIAL_SCAN | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        if (handle == INVALID_HANDLE_VALUE) {
            return false;
        }
        const std::unique_ptr<void, decltype(&CloseHandle)> file(handle, CloseHandle);
        FILE_ATTRIBUTE_TAG_INFO attributes{};
        LARGE_INTEGER size{};
        if (GetFileType(file.get()) != FILE_TYPE_DISK ||
            !GetFileInformationByHandleEx(file.get(), FileAttributeTagInfo, &attributes, sizeof(attributes)) ||
            (attributes.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) ||
            !GetFileSizeEx(file.get(), &size) || size.QuadPart != fileBytes) {
            return false;
        }

        struct HashHandles {
            HCRYPTPROV provider = 0;
            HCRYPTHASH hash = 0;
            ~HashHandles()
            {
                if (hash) {
                    CryptDestroyHash(hash);
                }
                if (provider) {
                    CryptReleaseContext(provider, 0);
                }
            }
        } handles;
        if (!CryptAcquireContextW(&handles.provider, nullptr, MS_ENH_RSA_AES_PROV_W, PROV_RSA_AES,
                                  CRYPT_VERIFYCONTEXT) ||
            !CryptCreateHash(handles.provider, CALG_SHA_256, 0, 0, &handles.hash)) {
            return false;
        }

        std::array<BYTE, 32768> buffer;
        auto remaining = static_cast<std::size_t>(fileBytes);
        while (remaining > 0) {
            const auto bytes = static_cast<DWORD>(remaining < buffer.size() ? remaining : buffer.size());
            DWORD read = 0;
            if (!ReadFile(file.get(), buffer.data(), bytes, &read, nullptr) || read != bytes ||
                !CryptHashData(handles.hash, buffer.data(), read, 0)) {
                return false;
            }
            remaining -= read;
        }
        std::array<BYTE, fileSha256.size()> digest{};
        auto digestBytes = static_cast<DWORD>(digest.size());
        return CryptGetHashParam(handles.hash, HP_HASHVAL, digest.data(), &digestBytes, 0) &&
               digestBytes == digest.size() && digest == fileSha256;
    }

    void* Address(std::uintptr_t rva) const noexcept
    {
        return reinterpret_cast<void*>(reinterpret_cast<std::uintptr_t>(module) + rva);
    }

    bool MappedSpan(std::uintptr_t rva, std::size_t size, bool readOnly = false) const noexcept
    {
        if (rva >= imageBytes || size > imageBytes - rva) {
            return false;
        }
        MEMORY_BASIC_INFORMATION info{};
        if (VirtualQuery(Address(rva), &info, sizeof(info)) != sizeof(info) ||
            info.AllocationBase != module || info.State != MEM_COMMIT || info.Type != MEM_IMAGE ||
            (readOnly && info.Protect != PAGE_READONLY)) {
            return false;
        }
        const auto address = reinterpret_cast<std::uintptr_t>(Address(rva));
        const auto start = reinterpret_cast<std::uintptr_t>(info.BaseAddress);
        return address >= start && address - start < info.RegionSize &&
               size <= info.RegionSize - (address - start);
    }

    template <std::size_t N>
    bool Matches(std::uintptr_t rva, const std::array<BYTE, N>& expected) const noexcept
    {
        std::array<BYTE, N> observed{};
        SIZE_T read = 0;
        return MappedSpan(rva, N) &&
               ReadProcessMemory(GetCurrentProcess(), Address(rva), observed.data(), observed.size(), &read) &&
               read == observed.size() && observed == expected;
    }
};

}
