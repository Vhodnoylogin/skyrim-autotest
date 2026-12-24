"""Prepare the CommonLib decoder repair for a pinned DevBench release externally.

Default is read-only review. --apply writes the repair, owned regressions and
an original-TU negative control, never builds, installs, commits or starts a game.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess

if __package__:
    from . import devbench_136_papyrus_text as papyrus_text
    from . import devbench_139_modal_papyrus_text as modal_text
else:
    import devbench_136_papyrus_text as papyrus_text
    import devbench_139_modal_papyrus_text as modal_text

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT
DEV_BENCH = 'cb0c0a9898f656e6df9697570026e7ef2705c44f'
SUBMODULES = {
    'lib/commonlibsse-ng': 'abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7',
    'lib/cpp-mcp': 'f1117d5286efe6477ddd14322703f034615b6c0e',
    'lib/commonlibsse-ng/extern/openvr': '60eb187801956ad277f1cae6680e3a410ee0873b',
}
TYPEINFO = 'lib/commonlibsse-ng/src/RE/T/TypeInfo.cpp'
BEFORE = 'a3766c4636da466eb416af393a89ea124ffc235c742c904d55fb62eca4d3f74d'
AFTER = '28b198b61889d9f8dcd479e4bb9333d8a8073a509df3d4515cbf4fae329d3ab9'
XMAKE_BEFORE = '285926cad0ca7305aef9b32373ea27223213b6b1dc6c8a20d187a6e9ea6e19cd'
RELEASES = {
    '1.36.0': (DEV_BENCH, XMAKE_BEFORE),
    '1.39.0': ('294f40e5b24ff5e75cd77ebb74da0fc4e7d35262',
               '9b2d12e8b1eb05776283b13bca71c9754434784c9334a45d5fa1b5debe9cc42c'),
}
OWNED = {
    'tests/regressions/TypeInfoArrayDecode.cpp': 'typeinfo_array_decode_136.cpp',
    'tests/regressions/TypeInfoPCH.h': 'typeinfo_assertion_pch.h',
}
FIXED_FUNCTION = b'''\t\tObjectTypeInfo* TypeInfo::GetTypeInfo() const
\t\t{
\t\t\tconst auto rawType = std::to_underlying(GetRawType());
\t\t\tif (rawType < std::to_underlying(RawType::kArraysEnd)) {
\t\t\t\treturn nullptr;
\t\t\t}
\t\t\tassert(IsObject() || IsObjectArray());
\t\t\t// Only bit 0 tags an object array; the other enum bits belong to the pointer.
\t\t\treturn reinterpret_cast<ObjectTypeInfo*>(rawType & ~std::to_underlying(RawType::kObject));
\t\t}'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    value = data.replace(b'\r\n', b'\n')
    if b'\r' in value or (b'\r\n' in data and data.count(b'\r\n') != value.count(b'\n')):
        raise ValueError('Mixed or bare-CR line endings are unsupported')
    return value


def original_eol(value, original):
    return value.replace(b'\n', b'\r\n') if b'\r\n' in original else value


def transform(data):
    """Pure, complete-preimage and complete-postimage checked function replacement."""
    text = canonical(data)
    if digest(text) != BEFORE:
        raise ValueError('Pinned TypeInfo preimage changed or was already patched')
    start = b'\t\tObjectTypeInfo* TypeInfo::GetTypeInfo() const\n'
    end = b'\n\n\t\tauto TypeInfo::GetUnmangledRawType() const'
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError('Ambiguous decoder function boundaries')
    first, last = text.index(start), text.index(end)
    if last <= first:
        raise ValueError('Invalid decoder function order')
    result = text[:first] + FIXED_FUNCTION + text[last:]
    if digest(result) != AFTER:
        raise ValueError('Patched TypeInfo postimage mismatch')
    return original_eol(result, data)


def external_source(path):
    source = Path(path).resolve()
    if (source == ROOT or ROOT in source.parents or
            any((parent / '.git').exists() for parent in source.parents) or
            {part.lower() for part in source.parts} & {'mods', 'data', 'overwrite', 'downloads'}):
        raise ValueError('Source must be an independent external development checkout')
    return source


def verify_checkout(source, devbench_commit=DEV_BENCH):
    def git(path, *args):
        return subprocess.check_output(['git', '-C', str(path), *args], text=True,
                                       stderr=subprocess.PIPE, timeout=30).strip()
    if git(source, 'remote', 'get-url', 'origin') != 'https://github.com/alandtse/devbench.git':
        raise ValueError('Unexpected official DevBench remote')
    if Path(git(source, 'rev-parse', '--show-toplevel')).resolve() != source:
        raise ValueError('Provide the independent disposable DevBench checkout root')
    for path, expected in {'.': devbench_commit, **SUBMODULES}.items():
        checkout = source / path
        if (git(checkout, 'rev-parse', 'HEAD') != expected or
                git(checkout, 'status', '--porcelain', '--untracked-files=all')):
            raise ValueError('Official checkout/submodule changed: ' + path)


def scene_location_utf8(data):
    """Explicit provider contract for inspect scene.location.name only."""
    source = canonical(data)
    name_site = b'if (const char* n = a_form->GetName(); n && *n)\n\t\t\t\t'
    edits = (
        (b'json IdentifyForm(const RE::TESForm* a_form)',
         b'json IdentifyForm(const RE::TESForm* a_form, bool locationUtf8 = false)'),
        (name_site + b'j["name"] = FromGame(n);',
         name_site + b'j["name"] = locationUtf8 && ::MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, n, -1, nullptr, 0) > 0\n'
         b'\t\t\t\t\t? std::string(n) : FromGame(n);'),
        (b'j["location"] = IdentifyForm(loc);', b'j["location"] = IdentifyForm(loc, true);'),
    )
    for before, after in edits:
        if source.count(before) != 1:
            raise ValueError('Expected one DevBench 1.39 scene location source site')
        source = source.replace(before, after)
    return original_eol(source, data)


def prepare(path, version='1.36.0', *, vr_papyrus=False, vr_modal_text=False, location_utf8=False):
    """Read and validate every source/output precondition before any file write."""
    if location_utf8 and not vr_modal_text:
        raise ValueError('VR location UTF-8 requires --vr-modal-text')
    if vr_papyrus and vr_modal_text:
        raise ValueError('Select one VR Papyrus composition')
    if (vr_papyrus or vr_modal_text) and version != '1.39.0':
        raise ValueError('The VR Papyrus composition requires DevBench 1.39.0')
    commit, xmake_before = RELEASES[version]
    source = external_source(path)
    verify_checkout(source, commit)
    inputs = {}
    source_files = (TYPEINFO, 'xmake.lua') + (('src/Papyrus.cpp',) if vr_papyrus or vr_modal_text else ())
    if location_utf8:
        source_files += ('src/Tools.cpp',)
    for relative in source_files:
        target = source / relative
        if target.is_symlink() or not target.resolve().is_relative_to(source):
            raise ValueError('Source file escapes checkout')
        inputs[target] = target.read_bytes()
    before = inputs[source / TYPEINFO]
    outputs = {source / TYPEINFO: transform(before)}
    xmake = canonical(inputs[source / 'xmake.lua'])
    if digest(xmake) != xmake_before:
        raise ValueError('Pinned upstream Xmake preimage changed')
    snippet = canonical((ROOT / 'tools/native/devbench_136_arraydecode.xmake.lua').read_bytes())
    outputs[source / 'xmake.lua'] = original_eol(xmake + b'\n' + snippet, inputs[source / 'xmake.lua'])
    for relative, owned in OWNED.items():
        outputs[source / relative] = canonical((ROOT / 'tools/native' / owned).read_bytes())
    composition = 'arraydecode'
    if vr_papyrus or vr_modal_text:
        papyrus = source / 'src/Papyrus.cpp'
        scalar = papyrus_text.transform(inputs[papyrus])
        if vr_modal_text:
            outputs[papyrus] = modal_text.transform(scalar)
            outputs[source / 'src/PapyrusText.h'] = modal_text.base_header_bytes()
            outputs[source / 'src/ModalPapyrusText.h'] = modal_text.modal_header_bytes()
            composition = 'vr-modal-text'
        else:
            outputs[papyrus] = scalar
            outputs[source / 'src/PapyrusText.h'] = papyrus_text.header_bytes()
            composition = 'vr-papyrus'
    if location_utf8:
        tools = source / 'src/Tools.cpp'
        outputs[tools] = scene_location_utf8(inputs[tools])
        composition += '-location-utf8'
    backup = source.parent / 'TypeInfo-before.cpp'
    release_family = version.rsplit('.', 1)[0].replace('.', '')
    receipt = source.parent / f'devbench-{release_family}-{composition}.json'
    outputs[backup] = before
    for target in [*outputs, receipt]:
        allowed = target in inputs or target in (backup, receipt)
        if (not allowed and not target.resolve().is_relative_to(source)) or target.is_symlink():
            raise ValueError('Repair output escapes checkout')
        if target not in inputs and target.exists():
            raise ValueError('Repair output already exists; no replay or overwrite')
    return source, inputs, outputs, receipt


@contextmanager
def exclusive_file(path, *, create=False):
    """Windows share-deny handle: other opens cannot write, rename or delete it."""
    if os.name != 'nt':
        raise ValueError('File application requires Windows exclusive handles; review is portable')
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = kernel.CreateFileW(str(path), 0xC0000000, 0, None, 1 if create else 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)
        raise
    with os.fdopen(descriptor, 'r+b', buffering=0) as stream:
        yield stream


def contents(stream):
    stream.seek(0)
    return stream.read()


def write_checked(path, stream, expected, data):
    if contents(stream) != expected:
        raise ValueError('Source changed before replacement: ' + str(path))
    stream.seek(0)
    if stream.write(data) != len(data):
        raise OSError('Incomplete repair write: ' + str(path))
    stream.truncate()
    stream.flush()
    os.fsync(stream.fileno())
    if contents(stream) != data:
        raise OSError('Repair readback failed: ' + str(path))


def checkpoint(receipt, state, *, initial=False):
    temporary = receipt if initial else receipt.with_suffix('.pending')
    with temporary.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(state, stream, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    if not initial:
        temporary.replace(receipt)


def apply(path, version='1.36.0', *, vr_papyrus=False, vr_modal_text=False, location_utf8=False):
    source, inputs, outputs, receipt = prepare(
        path, version, vr_papyrus=vr_papyrus, vr_modal_text=vr_modal_text, location_utf8=location_utf8)
    # Recheck immediately before the first write, including all captured files.
    if any(target.read_bytes() != before for target, before in inputs.items()):
        raise ValueError('Source changed after preparation; nothing written')
    result = {'sourceCommit': RELEASES[version][0], 'submodules': SUBMODULES,
              'canonicalTypeInfoBefore': BEFORE, 'canonicalTypeInfoAfter': AFTER,
              'gameValidated': False, 'installedFilesChanged': False, 'buildPerformed': False,
              'changes': [{'path': str(target), 'beforeSha256': digest(inputs[target]) if target in inputs else None,
                           'afterSha256': digest(data)} for target, data in outputs.items()]}
    if vr_papyrus or vr_modal_text:
        result['composition'] = receipt.stem
    state = {**result, 'completed': False, 'operations': [], 'rollback': [], 'stagedFilesRetained': True}
    checkpoint(receipt, state, initial=True)
    attempted = []
    with ExitStack() as leases:
        handles = {}
        try:
            # Hold both tracked-file leases through commit/rollback, not just
            # their initial read. Edits after receipt reservation are detected.
            for target, original in inputs.items():
                handles[target] = leases.enter_context(exclusive_file(target))
                if contents(handles[target]) != original:
                    raise ValueError('Source changed before replacement: ' + str(target))
            backup = source.parent / 'TypeInfo-before.cpp'
            # The verified, durable original exists before ANY tracked write.
            order = [backup, *[target for target in outputs if target not in inputs and target != backup], *inputs]
            for target in order:
                state['operations'].append({'path': str(target), 'state': 'pending'})
                checkpoint(receipt, state)
                if target not in handles:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    handles[target] = leases.enter_context(exclusive_file(target, create=True))
                if target in inputs:
                    attempted.append(target)
                write_checked(target, handles[target], inputs.get(target, b''), outputs[target])
                state['operations'][-1]['state'] = 'verified'
                checkpoint(receipt, state)
            if any(contents(handles[target]) != data for target, data in outputs.items()):
                raise OSError('Final leased output verification failed')
            state['completed'] = True
            checkpoint(receipt, state)
        except BaseException as error:
            state.update(completed=False, errorType=type(error).__name__)
            for target in reversed(attempted):
                rollback = {'path': str(target)}
                try:
                    current = contents(handles[target])
                    rollback['observedSha256'] = digest(current)
                    if current == inputs[target]:
                        rollback['state'] = 'unchanged'
                    elif current == outputs[target]:
                        write_checked(target, handles[target], outputs[target], inputs[target])
                        rollback['state'] = 'restored-original'
                    else:
                        rollback['state'] = 'unsafe-bytes-preserved'
                except BaseException as rollback_error:
                    rollback.update(state='rollback-unconfirmed', errorType=type(rollback_error).__name__)
                state['rollback'].append(rollback)
            try:
                checkpoint(receipt, state)
            except OSError:
                pass  # Keep the last durable pending journal and primary error.
            raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--devbench-version', choices=RELEASES, default='1.36.0')
    vr_variant = parser.add_mutually_exclusive_group()
    vr_variant.add_argument('--vr-papyrus', action='store_true',
                            help='also repair the scalar Game.GetGameSettingString producer for VR 1.39.0')
    vr_variant.add_argument('--vr-modal-text', action='store_true',
                            help='also repair VR 1.39.0 Game settings and approved MessageBoxMenu text returns')
    parser.add_argument('--location-utf8', action='store_true',
                        help='DevBench 1.39 only: use UTF-8 for inspect scene location names')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply:
        result = apply(args.source, args.devbench_version, vr_papyrus=args.vr_papyrus,
                       vr_modal_text=args.vr_modal_text, location_utf8=args.location_utf8)
    else:
        source, _, outputs, receipt = prepare(args.source, args.devbench_version, vr_papyrus=args.vr_papyrus,
                                              vr_modal_text=args.vr_modal_text, location_utf8=args.location_utf8)
        result = {'source': str(source), 'reviewOnly': True, 'writesPerformed': False,
                  'plannedFiles': [str(path) for path in outputs], 'receipt': str(receipt)}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
