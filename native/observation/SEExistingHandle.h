#pragma once

#include <RE/Skyrim.h>

#include "SEDirectPumpImage.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace autotest::observation {
namespace se_existing_handle {

// Skyrim SE 1.7.104.0, pinned by SEDirectPumpImage. Both the valid-handle
// branch and the existing-only native resolver address this same table.
inline constexpr std::uintptr_t imageSize = 0x03929000;
inline constexpr std::uintptr_t fastPathRva = 0x17E675;
inline constexpr std::uintptr_t lookupRva = 0x17ED00;  // Address Library ID 12332
inline constexpr std::uintptr_t tableRva = 0x21A4280;
inline constexpr std::uint32_t indexMask = 0x000FFFFF;
inline constexpr std::uint32_t ageMask = 0x03F00000;
inline constexpr std::uint32_t activeSlot = 0x04000000;

inline constexpr char fastPathBytes[] =
    "\x8b\x4a\x28\x44\x8b\xc1\x41\xc1\xe8\x0a\x4c\x8d\x35\xfa\x5b\x02"
    "\x02\x41\xf6\xc0\x01\x74\x13\xc1\xe9\x0b\x8b\xc1\x48\x03\xc0\x41"
    "\x8b\x04\xc6\x25\x00\x00\xf0\x03\x0b\xc1\x89\x03";
// Exact body of the existing-only resolver, excluding alignment padding.
inline constexpr char lookupBytes[] =
    "\x48\x89\x5c\x24\x10\x48\x89\x6c\x24\x18\x56\x57\x41\x57\x48\x83"
    "\xec\x20\x8b\x31\x48\x8b\xfa\x85\xf6\x0f\x84\xa1\x00\x00\x00\x33"
    "\xed\x4c\x89\x74\x24\x40\x44\x8b\xfe\x48\x8d\x05\x50\x55\x02\x02"
    "\x41\x81\xe7\xff\xff\x0f\x00\x81\xe6\x00\x00\xf0\x03\x45\x8b\xf7"
    "\x49\xc1\xe6\x04\x8d\x5d\xff\x4c\x03\xf0\x49\x8b\x46\x08\x48\x85"
    "\xc0\x48\x8d\x48\xe0\x48\x8b\x02\x48\x0f\x44\xcd\x48\x3b\xc1\x74"
    "\x2b\x48\x85\xc9\x74\x04\xf0\xff\x41\x28\x48\x89\x0a\x48\x85\xc0"
    "\x74\x1a\x48\x8d\x48\x20\x8b\xc3\xf0\x0f\xc1\x41\x08\xff\xc8\xa9"
    "\xff\x03\x00\x00\x75\x06\x48\x8b\x01\xff\x50\x08\x41\x8b\x06\x4c"
    "\x8b\x74\x24\x40\x0f\xba\xe0\x1a\x73\x19\x25\x00\x00\xf0\x03\x3b"
    "\xc6\x75\x10\x48\x8b\x0f\x8b\x41\x28\xc1\xe8\x0b\x41\x3b\xc7\x74"
    "\x3f\xeb\x03\x48\x8b\x0f\x48\x85\xc9\x74\x35\x48\x89\x2f\xeb\x17"
    "\x48\x8b\x0a\x48\x85\xc9\x74\x28\x33\xed\x48\x89\x2a\x48\x85\xc9"
    "\x74\x1e\xbb\xff\xff\xff\xff\x48\x83\xc1\x20\xf0\x0f\xc1\x59\x08"
    "\xff\xcb\xf7\xc3\xff\x03\x00\x00\x75\x06\x48\x8b\x01\xff\x50\x08"
    "\x48\x83\x3f\x00\x48\x8b\x5c\x24\x48\x48\x8b\x6c\x24\x50\x0f\x95"
    "\xc0\x48\x83\xc4\x20\x41\x5f\x5f\x5e\xc3";

struct Entry {
    std::uint32_t flags;
    std::uint32_t reserved;
    std::uintptr_t object;
};
static_assert(sizeof(Entry) == 16 && offsetof(Entry, object) == 8);
static_assert(tableRva + sizeof(Entry) * (indexMask + 1) <= imageSize);

inline bool ReadMapped(HMODULE image, std::uintptr_t rva, void* output, std::size_t size,
                       bool executable = false) noexcept
{
    if (rva >= imageSize || size > imageSize - rva) {
        return false;
    }
    const auto address = reinterpret_cast<std::uintptr_t>(image) + rva;
    const auto* source = reinterpret_cast<const void*>(address);
    MEMORY_BASIC_INFORMATION region{};
    if (VirtualQuery(source, &region, sizeof(region)) != sizeof(region) || region.AllocationBase != image ||
        region.State != MEM_COMMIT || region.Type != MEM_IMAGE) {
        return false;
    }
    const auto protection = region.Protect;
    if (executable ? protection != PAGE_EXECUTE_READ :
        protection != PAGE_READONLY && protection != PAGE_READWRITE && protection != PAGE_WRITECOPY) {
        return false;
    }
    const auto start = reinterpret_cast<std::uintptr_t>(region.BaseAddress);
    if (address < start || address - start >= region.RegionSize || size > region.RegionSize - (address - start)) {
        return false;
    }
    SIZE_T read = 0;
    return ReadProcessMemory(GetCurrentProcess(), source, output, size, &read) && read == size;
}

template <std::size_t N>
inline bool MatchesCode(HMODULE image, std::uintptr_t rva, const char (&signature)[N]) noexcept
{
    std::array<char, N - 1> actual{};
    return ReadMapped(image, rva, actual.data(), actual.size(), true) &&
           std::memcmp(actual.data(), signature, actual.size()) == 0;
}

inline bool SameActiveEntry(const Entry& entry, std::uintptr_t object, std::uint32_t age) noexcept
{
    return entry.object == object && (entry.flags & (activeSlot | ageMask)) == (activeSlot | age);
}

}

// This is used only by the exact SE outer-pump observation on the owned
// main thread. The caller retains the loaded reference and fences its world.
inline std::uint32_t ReadExistingSEHandle(RE::TESObjectREFR& reference)
{
    using namespace se_existing_handle;
    const auto image = SEDirectPumpImage::Get().module;
    if (!image || image != GetModuleHandleW(nullptr) || !MatchesCode(image, fastPathRva, fastPathBytes) ||
        !MatchesCode(image, lookupRva, lookupBytes)) {
        return 0;
    }

    const auto& counted = static_cast<const RE::BSHandleRefObject&>(reference);
    const auto before = counted.GetRefCount();
    const auto index = before >> 11;
    constexpr auto countMask = static_cast<std::uint32_t>(RE::BSHandleRefObject::kRefCountMask);
    if (!(before & countMask) || !(before & RE::BSHandleRefObject::kHandleValid) || index > indexMask) {
        return 0;
    }

    const auto object = reinterpret_cast<std::uintptr_t>(&counted);
    const auto entryRva = tableRva + index * sizeof(Entry);
    Entry entry{};
    if (!ReadMapped(image, entryRva, &entry, sizeof(entry))) {
        return 0;
    }
    const auto age = entry.flags & ageMask;
    if (!SameActiveEntry(entry, object, age)) {
        return 0;
    }
    const RE::RefHandle handle = index | age;
    if (!handle) {
        return 0;
    }

    // Same ABI as RE::LookupReferenceByHandle, resolved from the checked body
    // above. A successful lookup holds the existing object for the recheck.
    using Lookup = bool (*)(const RE::RefHandle&, RE::NiPointer<RE::TESObjectREFR>&);
    const auto lookup = reinterpret_cast<Lookup>(reinterpret_cast<std::uintptr_t>(image) + lookupRva);
    RE::NiPointer<RE::TESObjectREFR> resolved;
    if (!lookup(handle, resolved) || resolved.get() != &reference ||
        !ReadMapped(image, entryRva, &entry, sizeof(entry)) || !SameActiveEntry(entry, object, age)) {
        return 0;
    }
    const auto after = counted.GetRefCount();
    return (after & countMask) && (after & ~countMask) == (before & ~countMask) ? handle : 0;
}

}
