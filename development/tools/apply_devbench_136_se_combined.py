"""Stage the general SE DevBench candidate in a pinned disposable source tree."""
import argparse
import json
from pathlib import Path
import subprocess

if __package__:
    from . import apply_devbench_136_arraydecode as decoder
    from . import apply_devbench_136_hit_witness as hit
    from . import apply_devbench_136_inventory_menu as inventory
    from . import devbench_136_papyrus_text as papyrus_text
    from . import devbench_136_se_look as look
else:
    import apply_devbench_136_arraydecode as decoder
    import apply_devbench_136_hit_witness as hit
    import apply_devbench_136_inventory_menu as inventory
    import devbench_136_papyrus_text as papyrus_text
    import devbench_136_se_look as look


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT
NPC_SOURCE = ('NPCPersistence.cpp', 'NPCPersistence.h', 'CharacterCollision.h')
INVENTORY_SOURCE = inventory.INVENTORY_SOURCE
NPC_BASE = 'c83066881b8f256d268fbde8e187288362d2e0d3'
TOOLS_EDITS = (
    (b'#include "Tools.h"\n', b'#include "Tools.h"\n#include "EngineHitWitness.h"\n'
     b'#include "InventoryMenuReadback.h"\n#include "NPCPersistence.h"\n'),
    (b'\t\tRegisterInputTool(a_registry, a_events);\n',
     b'\t\tRegisterInputTool(a_registry, a_events);\n'
     b'\t\tInventoryMenuReadback::Register(a_registry);\n'
     b'\t\tif (!REL::Module::IsVR()) {\n'
     b'\t\t\tEngineHitWitness::Register(a_registry);\n'
     b'\t\t\tNPCPersistence::Register(a_registry);\n\t\t}\n'),
)
MAIN_EDITS = (
    (b'#include "EngineHitWitness.h"\n', b'#include "EngineHitWitness.h"\n#include "NPCPersistence.h"\n'),
    (b'\t\tdvb::EngineHitWitness::OnMessage(a_msg);\n',
     b'\t\tif (!REL::Module::IsVR()) {\n'
     b'\t\t\tdvb::EngineHitWitness::OnMessage(a_msg);\n'
     b'\t\t\tdvb::NPCPersistence::OnSKSEMessage(a_msg);\n\t\t}\n'),
    (b'\tSKSE::Init(a_skse);\n',
     b'\tSKSE::Init(a_skse);\n\tif (!REL::Module::IsVR())\n\t\tdvb::NPCPersistence::Initialize();\n'),
)


def _git(source, *args):
    return subprocess.check_output(['git', '-C', str(source), *args], stderr=subprocess.PIPE, timeout=30)


def _stock(source, relative, commit):
    return _git(source, 'show', f'{commit}:{relative}')


def _changed(source):
    tracked = _git(source, 'diff', '--name-only', '-z', '--ignore-submodules=dirty', 'HEAD')
    unknown = _git(source, 'ls-files', '-z', '--others', '--exclude-standard')
    return {path.decode('utf-8') for path in (tracked + unknown).split(b'\0') if path}


def _decoder_inputs(source, commit):
    allowed = {'xmake.lua', 'xmake-requires.lock', *decoder.OWNED}
    if _changed(source) - allowed or _git(source, 'ls-files', '--others', '-z', '--', 'src'):
        raise ValueError('Unexpected local DevBench source. Use the decoder-only checkout')
    common = source / 'lib/commonlibsse-ng'
    decoder_relative = 'src/RE/T/TypeInfo.cpp'
    if _changed(common) != {decoder_relative}:
        raise ValueError('Unexpected CommonLib changes; require only the pinned decoder repair')
    for relative in ('lib/cpp-mcp', 'lib/commonlibsse-ng/extern/openvr'):
        if _changed(source / relative):
            raise ValueError('Unexpected local dependency source: ' + relative)
    original = decoder.canonical(_stock(source, 'xmake.lua', commit))
    extension = decoder.canonical((ROOT / 'tools/native/devbench_136_arraydecode.xmake.lua').read_bytes())
    if decoder.canonical((source / 'xmake.lua').read_bytes()) != original + b'\n' + extension:
        raise ValueError('Unexpected Xmake source or decoder regression targets')
    if decoder.digest(decoder.canonical((common / decoder_relative).read_bytes())) != decoder.AFTER:
        raise ValueError('Apply the exact CommonLib decoder repair first')
    for relative, owned in decoder.OWNED.items():
        expected = decoder.canonical((ROOT / 'tools/native' / owned).read_bytes())
        if decoder.canonical((source / relative).read_bytes()) != expected:
            raise ValueError('Unexpected decoder regression input: ' + relative)
    return {relative: decoder.digest((source / relative).read_bytes()) for relative in (
        decoder.TYPEINFO, 'xmake.lua', 'xmake-requires.lock', *decoder.OWNED)}


def _combined_core(tools, main):
    return (hit._patch(tools, tools, TOOLS_EDITS, 'Tools.cpp'),
            hit._patch(main, main, (*hit.MAIN_EDITS, *MAIN_EDITS, *look.MAIN_EDITS), 'main.cpp'))


def prepare(path, version='1.36.0', *, location_utf8=False):
    if location_utf8 and version != '1.39.0':
        raise ValueError('SE location UTF-8 requires DevBench 1.39.0')
    commit, _ = decoder.RELEASES[version]
    source, inputs, outputs, _, _ = hit.prepare(path, commit)
    decoder_hashes = _decoder_inputs(source, commit)
    tools, main = (source / 'src' / name for name in ('Tools.cpp', 'main.cpp'))
    outputs[tools], outputs[main] = _combined_core(inputs[tools], inputs[main])
    if location_utf8:
        outputs[tools] = decoder.scene_location_utf8(outputs[tools])
    keyboard, papyrus = (source / 'src' / name for name in ('KeyboardInput.cpp', 'Papyrus.cpp'))
    for target in (keyboard, papyrus):
        if target.is_symlink() or not target.resolve().is_relative_to(source):
            raise ValueError('Native source escapes the checkout: ' + target.name)
        inputs[target] = target.read_bytes()
    outputs[keyboard] = inventory._patch(inputs[keyboard], _stock(source, 'src/KeyboardInput.cpp', commit),
                                         (*inventory.KEYBOARD_EDITS, *look.KEYBOARD_EDITS), keyboard.name)
    outputs[papyrus] = papyrus_text.transform(inputs[papyrus])
    outputs[source / 'src/PapyrusText.h'] = papyrus_text.header_bytes()
    for name in (*INVENTORY_SOURCE, *NPC_SOURCE, look.HEADER):
        owned = MAIN / 'native/devbench' / name
        if owned.is_symlink() or not owned.is_file():
            raise ValueError('Owned native source unavailable: ' + name)
        outputs[source / 'src' / name] = owned.read_bytes()
    receipt = source.parent / 'se-combined-staging.json'
    for target in [*outputs, receipt]:
        if target.is_symlink() or (target != receipt and not target.resolve().is_relative_to(source)):
            raise ValueError('Combined staging output escapes the checkout')
        if target not in inputs and target.exists():
            raise ValueError('Combined staging output already exists; use a fresh checkout')
    release_family = version.rsplit('.', 1)[0].replace('.', '')
    return source, inputs, outputs, receipt, {
        'schemaVersion': 1, 'composition': f'devbench-{release_family}-se-combined', 'source': str(source),
        'devBenchCommit': commit, 'submodules': hit.SUBMODULES, 'npcSourceBase': NPC_BASE,
        'features': ['npc_persistence', 'inventory_menu', 'input.tapUi', 'input.fencedHold', 'se_look_input', 'engine_hits',
                     'papyrus.Game.GetGameSettingString.utf8'] + (['scene.location.name.utf8'] if location_utf8 else []),
        'buildPerformed': False, 'gameValidated': False, 'installedFilesChanged': False,
        'decoderSha256': decoder_hashes,
        'beforeSha256': {p.relative_to(source).as_posix(): decoder.digest(data) for p, data in inputs.items()},
        'stagedSha256': {p.relative_to(source).as_posix(): decoder.digest(data) for p, data in outputs.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--devbench-version', choices=decoder.RELEASES, default='1.36.0')
    parser.add_argument('--location-utf8', action='store_true',
                        help='DevBench 1.39 only: use UTF-8 for inspect scene location names')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    plan = prepare(args.source, args.devbench_version, location_utf8=args.location_utf8)
    result = hit.stage(plan) if args.apply else {
        **plan[4], 'reviewOnly': True, 'writesPerformed': False, 'receipt': str(plan[3]),
    }
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
