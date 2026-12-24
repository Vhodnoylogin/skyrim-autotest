#pragma once

#include "PapyrusText.h"

namespace dvb::PapyrusText
{
    // These fields copy the observed Scaleform strings directly into Papyrus.
    // Keep the existing contract for other menus and other UI string paths.
    inline Encoding ModalReturnEncoding(std::string_view script, std::string_view function, bool member,
                                        bool scalarString, std::string_view menu, std::string_view field)
    {
        if (scalarString && !member && EqualName(script, "UI") && EqualName(function, "GetString") &&
            menu == "MessageBoxMenu" &&
            (field == "_root.MessageMenu.Message.text" ||
             field == "_root.MessageMenu.Buttons.Button0.ButtonText.text" ||
             field == "_root.MessageMenu.Buttons.Button1.ButtonText.text")) {
            return Encoding::utf8;
        }
        return ReturnEncoding(script, function, member, scalarString);
    }
}
