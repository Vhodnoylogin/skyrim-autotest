"""Pinned modal-text layer for the existing DevBench 1.39.0 VR scalar overlay."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT

if __package__:
    from . import devbench_136_papyrus_text as papyrus_text
else:
    import devbench_136_papyrus_text as papyrus_text


SOURCE_EDITS = (
    (b'#include "PapyrusText.h"\n', b'#include "ModalPapyrusText.h"\n'),
    (b'const auto returnEncoding = PapyrusText::ReturnEncoding(script, function, hasSelf, result.IsString());',
     b'const bool explicitTextArgs = argsJson.size() == 2 && argsJson[0].is_string() && argsJson[1].is_string();\n'
     b'\t\t\tconst auto returnEncoding = PapyrusText::ModalReturnEncoding(script, function, hasSelf, result.IsString(),\n'
     b'\t\t\t\texplicitTextArgs ? std::string_view(argsJson[0].get_ref<const std::string&>()) : std::string_view{},\n'
     b'\t\t\t\texplicitTextArgs ? std::string_view(argsJson[1].get_ref<const std::string&>()) : std::string_view{});'),
)
DIAGNOSTIC_EDIT = (b'Game.GetGameSettingString returned invalid UTF-8', b'Papyrus string returned invalid UTF-8')
SOURCE_AFTER = 'c10441091863bbcfea1407f4b11acf1161067ed9987583cd664242f58cc8cac9'
BASE_HEADER_AFTER = 'fb5191a99c26c1223a3baf70f0a608728031c3611e0d147b8ffc9badb2056249'
MODAL_HEADER_SHA256 = '214368c0a92aaa08333e69c13ec79e5360102395035eb678220830ffd23ab4b4'


def _replace(text, edits):
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError('Pinned VR modal text seam is missing or ambiguous')
        text = text.replace(before, after, 1)
    return text


def transform(scalar_source):
    """Expand encoding selection at the explicitly typed scalar return boundary."""
    canonical = papyrus_text._canonical(scalar_source)
    if papyrus_text._digest(canonical) != papyrus_text.AFTER:
        raise ValueError('Pinned scalar Papyrus postimage changed')
    result = _replace(canonical, SOURCE_EDITS)
    if papyrus_text._digest(result) != SOURCE_AFTER:
        raise ValueError('Pinned VR modal Papyrus postimage changed')
    return result.replace(b'\n', b'\r\n') if b'\r\n' in scalar_source else result


def base_header_bytes():
    # Only the opt-in VR composition uses the wider diagnostic wording.
    original = papyrus_text.header_bytes()
    result = _replace(papyrus_text._canonical(original), (DIAGNOSTIC_EDIT,))
    if papyrus_text._digest(result) != BASE_HEADER_AFTER:
        raise ValueError('Pinned VR modal diagnostic header changed')
    return result.replace(b'\n', b'\r\n') if b'\r\n' in original else result


def modal_header_bytes():
    path = MAIN / 'native/devbench/ModalPapyrusText.h'
    data = path.read_bytes()
    if papyrus_text._digest(papyrus_text._canonical(data)) != MODAL_HEADER_SHA256:
        raise ValueError('Pinned VR modal selection header changed')
    return data
