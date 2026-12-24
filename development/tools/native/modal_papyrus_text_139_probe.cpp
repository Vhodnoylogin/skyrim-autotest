// Offline tests for the staged VR source. Optional hexadecimal input replays
// original returned bytes through the same compiled producer helpers.
#include "ModalPapyrusText.h"

#include <charconv>
#include <iostream>

namespace
{
    using namespace dvb::PapyrusText;
    constexpr auto menu = "MessageBoxMenu";
    constexpr auto body = "_root.MessageMenu.Message.text";
    constexpr auto first = "_root.MessageMenu.Buttons.Button0.ButtonText.text";
    constexpr auto second = "_root.MessageMenu.Buttons.Button1.ButtonText.text";

    bool CheckScope()
    {
        for (const auto* field : {body, first, second}) {
            if (ModalReturnEncoding("ui", "GETSTRING", false, true, menu, field) != Encoding::utf8) {
                return false;
            }
        }
        return ModalReturnEncoding("Game", "GetGameSettingString", false, true, "", "") == Encoding::utf8 &&
            ModalReturnEncoding("UI", "GetString", true, true, menu, body) == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, false, menu, body) == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, "InventoryMenu", body) == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, "messageboxmenu", body) == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, menu, "") == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, "", "") == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, menu, "unproved-field") == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetString", false, true, menu, "_root.MessageMenu.Buttons.Button0._name") == Encoding::engineAnsi &&
            ModalReturnEncoding("UI", "GetStringArray", false, true, menu, body) == Encoding::engineAnsi &&
            ModalReturnEncoding("Other", "GetString", false, true, menu, body) == Encoding::engineAnsi;
    }
}

int main(int argc, char** argv)
{
    using namespace dvb::PapyrusText;
    if (!CheckScope() || argc > 2) {
        return 1;
    }
    const auto encoding = ModalReturnEncoding("UI", "GetString", false, true, menu, body);
    const auto label = ModalReturnEncoding("UI", "GetString", false, true, menu, second);
    constexpr auto russian = "\xD0\x9E\xD1\x82\xD0\xBC\xD0\xB5\xD0\xBD\xD0\xB0";
    if (Decode(russian, encoding, 1251) != russian || Decode(russian, label, 1251) != russian ||
        Decode(russian, Encoding::engineAnsi, 1251) == russian ||
        Decode("\xCE\xF2\xEC\xE5\xED\xE0", Encoding::engineAnsi, 1251) != russian) {
        return 2;
    }
    for (const auto* invalid : {"\xCE\xF2\xEC\xE5\xED\xE0", "\xC0\xAF", "\xED\xA0\x80", "\xE2\x82"}) {
        try {
            (void)Decode(invalid, encoding, 1251);
            return 3;
        } catch (const std::invalid_argument&) {
        }
    }
    if (argc == 2) {
        const std::string_view hex(argv[1]);
        if (hex.empty() || hex.size() % 2 != 0) {
            return 4;
        }
        std::string bytes;
        for (std::size_t i = 0; i < hex.size(); i += 2) {
            unsigned value = 0;
            const auto end = hex.data() + i + 2;
            const auto parsed = std::from_chars(end - 2, end, value, 16);
            if (parsed.ec != std::errc{} || parsed.ptr != end) {
                return 4;
            }
            bytes.push_back(static_cast<char>(value));
        }
        std::cout << Decode(std::string_view(bytes), encoding, 1251);
    }
    return 0;
}
