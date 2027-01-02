#pragma once
#include <algorithm>
#include <cstdint>
#include <optional>
#include <span>
#include <string_view>

namespace observer::world::save_menu {
// Only the fixed prefix of a Skyrim ESS is needed. The number is a character-local
// save number, so it must be unique in both views to identify a row by itself.
inline std::optional<std::uint32_t> headerNumber(std::string_view bytes,std::uintmax_t size) {
    if (bytes.size()<27 || size<27 || !bytes.starts_with("TESV_SAVEGAME")) return {};
    auto le=[&](unsigned offset,unsigned count=4) {
        std::uint32_t value=0;
        for (unsigned i=0;i<count;++i)
            value|=static_cast<std::uint32_t>(static_cast<unsigned char>(bytes[offset+i]))<<(8*i);
        return value;
    };
    const auto length=le(13),version=le(17),nameSize=le(25,2);
    if (length<10+nameSize || length>size-17 || version!=12) return {};
    return le(21);
}
inline std::optional<std::size_t> visibleIndex(std::span<const std::uint32_t> files,
    std::span<const std::uint32_t> rows,std::uint32_t number) {
    if (std::count(files.begin(),files.end(),number)!=1 ||
        std::count(rows.begin(),rows.end(),number)!=1) return {};
    return std::find(rows.begin(),rows.end(),number)-rows.begin();
}
}
