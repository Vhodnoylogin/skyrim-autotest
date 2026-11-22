#pragma once

#include "GameText.h"
#include <limits>
#include <stdexcept>

// String encodings belong to the producer boundary, not to the modal classifier.
// The observed Game setting native returns UTF-8; legacy engine form text keeps
// the existing explicit ANSI conversion. Never guess encoding from byte shape.
namespace dvb::PapyrusText
{
    enum class Encoding { engineAnsi, utf8 };

    inline bool EqualName(std::string_view a, std::string_view b)
    {
        if (a.size() != b.size()) return false;
        const auto lower = [](char c) { return c >= 'A' && c <= 'Z' ? c + ('a' - 'A') : c; };
        for (std::size_t i = 0; i < a.size(); ++i)
            if (lower(a[i]) != lower(b[i])) return false;
        return true;
    }

    inline Encoding ReturnEncoding(std::string_view script, std::string_view function, bool member, bool scalarString)
    {
        return scalarString && !member && EqualName(script, "Game") && EqualName(function, "GetGameSettingString")
            ? Encoding::utf8 : Encoding::engineAnsi;
    }

    inline std::string Decode(std::string_view value, Encoding encoding, UINT engineCodePage = CP_ACP)
    {
        if (encoding == Encoding::engineAnsi) return FromGame(value, engineCodePage);
        if (value.size() > static_cast<std::size_t>(std::numeric_limits<int>::max()) ||
            (!value.empty() && ::MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
                value.data(), static_cast<int>(value.size()), nullptr, 0) == 0))
            throw std::invalid_argument("Game.GetGameSettingString returned invalid UTF-8");
        return std::string(value);
    }

    inline std::string Decode(const char* value, Encoding encoding, UINT engineCodePage = CP_ACP)
    {
        return value ? Decode(std::string_view(value), encoding, engineCodePage) : std::string{};
    }
}
