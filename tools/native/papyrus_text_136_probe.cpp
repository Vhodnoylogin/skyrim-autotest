// Authored offline regression for the narrow Papyrus text overlay.
// Compile with the Windows SDK and the pinned external DevBench src include path
// for GameText.h. Keep that upstream file and its COPYING/EXCEPTIONS external.
// Checks remain active under NDEBUG. This program never queries a game.
#include "PapyrusText.h"
#include <string>
#include <string_view>

namespace {
bool Rejects(const char* value) {
    try {
        (void)dvb::PapyrusText::Decode(value, dvb::PapyrusText::Encoding::utf8);
    } catch (const std::invalid_argument&) {
        return true;
    }
    return false;
}
}

int main() {
    using namespace dvb::PapyrusText;
    if (ReturnEncoding("Game", "GetGameSettingString", false, true) != Encoding::utf8 ||
        ReturnEncoding("gAmE", "GETGAMESETTINGSTRING", false, true) != Encoding::utf8) return 1;
    if (ReturnEncoding("Game", "GetGameSettingString", true, true) != Encoding::engineAnsi ||
        ReturnEncoding("Other", "GetGameSettingString", false, true) != Encoding::engineAnsi ||
        ReturnEncoding("Game", "GetGameSettingStringExtra", false, true) != Encoding::engineAnsi ||
        ReturnEncoding("Game", "GetGameSettingString", false, false) != Encoding::engineAnsi) return 2;
    const std::string withNul("before\0after", 12);
    if (Decode(std::string_view(withNul), Encoding::utf8) != withNul) return 3;
    const char* utf8 = "\xD0\x9E\xD1\x82\xD0\xBC\xD0\xB5\xD0\xBD\xD0\xB0";
    if (Decode(utf8, Encoding::utf8, 1251) != utf8 ||
        Decode("OK", Encoding::utf8, 1251) != "OK" ||
        !Decode("", Encoding::utf8, 1251).empty() ||
        !Decode(nullptr, Encoding::utf8, 1251).empty()) return 4;
    if (Decode(utf8, Encoding::engineAnsi, 1251) == utf8 ||
        Decode("\xCE\xF2\xEC\xE5\xED\xE0", Encoding::engineAnsi, 1251) != utf8) return 5;
    for (const char* invalid : {"\xCE\xF2\xEC\xE5\xED\xE0", "\xC0\xAF", "\xED\xA0\x80",
                                "\xF4\x90\x80\x80", "\xE2\x82"}) {
        if (!Rejects(invalid)) return 6;
    }
    return 0;
}
