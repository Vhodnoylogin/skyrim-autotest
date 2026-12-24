"""Pure port of the owner's narrow, final Game.GetGameSettingString repair.

Only authored overlay code belongs here. The caller supplies the pinned upstream
Papyrus.cpp and retains its DevBench COPYING and EXCEPTIONS externally. This
module has no CLI, file mutation, compiler, installation or game entry point.
"""
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT


DEV_BENCH = 'cb0c0a9898f656e6df9697570026e7ef2705c44f'
BEFORE = '2510aeb4f8e37b4d43776b42f3d54a1ce911a215fac2f13095e2edb6885c769d'
AFTER = '4a5934c95499155086d9f48b84dd611cb0b56b950310b910daf58ec559e0e573'
HEADER_SHA256 = 'c58c51217682132113074e2a32b3fe3b5db8cffc8195f201e29a017c60018dcc'
HEADER_CANONICAL_SHA256 = '1845c0bd5ed3ddd367cd0f481580e2f2ad016863894fd8596404a21fadc2771b'
GAME_TEXT_SHA256 = '05a68e9b438f0a40c8dc3386df9f60d1d87f8f8597201865105f2fd9b9dcfdd0'
# Final owned helper from CLAW's papyrus-text-provider-01; the earlier staging
# receipt predates its explicit-length string_view overload and is not a source pin.
ORIGIN = 'claw-private-settings-provider-build/1: finalProductionSources'

EDITS = (
    (b'#include "PapyrusDefaults.h"\n',
     b'#include "PapyrusDefaults.h"\n#include "PapyrusText.h"\n'),
    (b'const BSScript::Variable& a_var)\n\t\t{\n\t\t\tif (a_var.IsBool())',
     b'const BSScript::Variable& a_var, PapyrusText::Encoding a_encoding = PapyrusText::Encoding::engineAnsi)\n'
     b'\t\t{\n\t\t\tif (a_var.IsBool())'),
    (b'return FromGame(a_var.GetString());',
     b'return PapyrusText::Decode(a_var.GetString(), a_encoding);'),
    (b'return MainThread::RunAndWait([result, filled]() -> json {',
     b'const auto returnEncoding = PapyrusText::ReturnEncoding(script, function, hasSelf, result.IsString());\n'
     b'\t\t\treturn MainThread::RunAndWait([result, filled, returnEncoding]() -> json {'),
    (b'{ "returned", VariableToJson(vm, result) },',
     b'{ "returned", VariableToJson(vm, result, returnEncoding) },'),
)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(data):
    if type(data) is not bytes:
        raise ValueError('Papyrus transform requires exact source bytes')
    text = data.replace(b'\r\n', b'\n')
    if b'\r' in text or (b'\r\n' in data and data.count(b'\r\n') != text.count(b'\n')):
        raise ValueError('Mixed or bare-CR Papyrus source is unsupported')
    return text


def header_bytes():
    """Read only the exact final authored helper; never silently select a draft."""
    path = MAIN / 'native/devbench/PapyrusText.h'
    raw = path.read_bytes()
    if _digest(_canonical(raw)) != HEADER_CANONICAL_SHA256:
        raise ValueError('Owned final PapyrusText helper differs from its reviewed pin')
    return raw


def transform(original_stock_bytes):
    """Return the exact narrow postimage, preserving uniform LF or CRLF input.

    The complete before/after hashes and unique seams exclude changes to other
    native strings, arrays, form text, ANSI conversion or the modal classifier.
    The helper selects UTF-8 only for a global scalar Game.GetGameSettingString.
    """
    text = _canonical(original_stock_bytes)
    if len(text) != 31386 or _digest(text) != BEFORE:
        raise ValueError('Pinned stock Papyrus preimage changed or was already patched')
    for before, after in EDITS:
        if text.count(before) != 1:
            raise ValueError('Papyrus text repair seam is missing or ambiguous')
        text = text.replace(before, after, 1)
    if len(text) != 31642 or _digest(text) != AFTER:
        raise ValueError('Narrow Papyrus text repair postimage or scope differs')
    return text.replace(b'\n', b'\r\n') if b'\r\n' in original_stock_bytes else text
