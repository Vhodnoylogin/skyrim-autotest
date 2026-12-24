"""Prepare the read-only Inventory probe in an external DevBench 1.36 source copy."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


DEV_BENCH = 'cb0c0a9898f656e6df9697570026e7ef2705c44f'
COMMON_LIB = 'abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7'
ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT
INVENTORY_SOURCE = ('InventoryMenuReadback.cpp', 'InventoryMenuReadback.h',
                    'InventoryFocusEvidence.h', 'InventoryListEvidence.h')


TOOLS_EDITS = (
    (b'#include "Tools.h"\n', b'#include "Tools.h"\n#include "InventoryMenuReadback.h"\n'),
    (b'\t\tRegisterInputTool(a_registry, a_events);\n',
     b'\t\tRegisterInputTool(a_registry, a_events);\n\t\tInventoryMenuReadback::Register(a_registry);\n'),
)

KEYBOARD_EDITS = (
    (b'"status", "down", "up", "tap", "sequence", "releaseAll"',
     b'"status", "down", "up", "tap", "tapUi", "sequence", "releaseAll"'),
    (b'bool a_requireFresh = false)', b'bool a_requireFresh = false, bool a_repeat = true)'),
    (b'QueueButton(acquired.lease, true, 0.0F)', b'QueueButton(acquired.lease, true, 0.0F, a_repeat)'),
    (b'json Tap(const KeyboardKey& a_key, const std::string& a_owner, int a_durationMs)',
     b'json Tap(const KeyboardKey& a_key, const std::string& a_owner, int a_durationMs, bool a_uiPulse = false)'),
    (b'a_durationMs + 2000), true);', b'a_durationMs + 2000), true, !a_uiPulse);'),
    (b'const bool stalled = !GameClock::SleepMs(a_durationMs);',
     b'bool stalled = false;\n'
     b'\t\t\t\tif (a_uiPulse) {\n'
     b'\t\t\t\t\t// The gameplay clock can stop while the UI handles normal key events.\n'
     b'\t\t\t\t\tstd::this_thread::sleep_for(milliseconds(a_durationMs));\n'
     b'\t\t\t\t} else {\n'
     b'\t\t\t\t\tstalled = !GameClock::SleepMs(a_durationMs);\n'
     b'\t\t\t\t}'),
    (b'{ "action", "tap" },\n\t\t\t\t\t{ "durationMs", a_durationMs }',
     b'{ "action", a_uiPulse ? "tapUi" : "tap" },\n\t\t\t\t\t{ "durationMs", a_durationMs }'),
    (b'QueueResult QueueButton(const KeyboardLease& a_lease, bool a_down, float a_heldSecs)',
     b'QueueResult QueueButton(const KeyboardLease& a_lease, bool a_down, float a_heldSecs, bool a_repeat = true)'),
    (b'if (a_down) {\n\t\t\t\t\t\tg_repeatingKeys.push_back',
     b'if (a_down && a_repeat) {\n\t\t\t\t\t\tg_repeatingKeys.push_back'),
    (b'EngageForHold();\n\t\t\t\t\t} else {\n\t\t\t\t\t\tstd::erase_if(g_repeatingKeys',
     b'EngageForHold();\n\t\t\t\t\t} else if (!a_down) {\n\t\t\t\t\t\tstd::erase_if(g_repeatingKeys'),
    (b'if (action == "tap")\n\t\t\t\treturn KeyboardManager::Get().Tap(ParseKey(a_args), owner,\n'
     b'\t\t\t\t\tBoundedInteger(a_args, "durationMs", kDefaultTapMs, 10, 5000));',
     b'if (action == "tap" || action == "tapUi")\n\t\t\t\treturn KeyboardManager::Get().Tap(ParseKey(a_args), owner,\n'
     b'\t\t\t\t\tBoundedInteger(a_args, "durationMs", kDefaultTapMs, 10, action == "tapUi" ? 100 : 5000),\n'
     b'\t\t\t\t\taction == "tapUi");'),
    (b'"down", "up", "tap", "click", "move", "sequence", "stop", "releaseAll"',
     b'"down", "up", "tap", "tapUi", "click", "move", "sequence", "stop", "releaseAll"'),
    (b'\t\tstd::string ResolveOwner(const json& a_args, const ToolContext& a_ctx)',
     b'\t\tstd::optional<std::uint64_t> ExpectedGeneration(const json& a_args)\n'
     b'\t\t{\n'
     b'\t\t\tconst auto value = a_args.find("expectedGeneration");\n'
     b'\t\t\tif (value == a_args.end())\n'
     b'\t\t\t\treturn std::nullopt;\n'
     b'\t\t\tif (value->is_number_unsigned()) {\n'
     b'\t\t\t\tconst auto generation = value->get<std::uint64_t>();\n'
     b'\t\t\t\tif (generation > 0)\n'
     b'\t\t\t\t\treturn generation;\n'
     b'\t\t\t} else if (value->is_number_integer()) {\n'
     b'\t\t\t\tconst auto generation = value->get<std::int64_t>();\n'
     b'\t\t\t\tif (generation > 0)\n'
     b'\t\t\t\t\treturn static_cast<std::uint64_t>(generation);\n'
     b'\t\t\t}\n'
     b'\t\t\tthrow ToolError(400, "expectedGeneration must be a positive uint64");\n'
     b'\t\t}\n\n'
     b'\t\tstd::string ResolveOwner(const json& a_args, const ToolContext& a_ctx)'),
    (b'{ "maximumMaxHoldMs", kMaximumMaxHoldMs },',
     b'{ "maximumMaxHoldMs", kMaximumMaxHoldMs },\n'
     b'\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t{ "fencedHold", json{ { "version", 1 }, { "rejectExpiredPress", true },\n'
     b'\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t\t{ "releaseGenerationArgument", "expectedGeneration" } } },'),
    (b'json Status()\n\t\t\t{\n\t\t\t\tconst auto now = NowMs();\n\t\t\t\tjson       held = json::array();\n'
     b'\t\t\t\t{\n\t\t\t\t\tstd::lock_guard lock(m_mutex);',
     b'json Status()\n\t\t\t{\n\t\t\t\tjson held = json::array();\n'
     b'\t\t\t\t{\n\t\t\t\t\tstd::lock_guard lock(m_mutex);\n'
     b'\t\t\t\t\tconst auto now = NowMs();'),
    (b'json Up(const KeyboardKey& a_key, const std::string& a_owner, bool a_force = false,\n'
     b'\t\t\t\tstd::string_view a_reason = "request")',
     b'json Up(const KeyboardKey& a_key, const std::string& a_owner, bool a_force = false,\n'
     b'\t\t\t\tstd::string_view a_reason = "request", std::optional<std::uint64_t> a_expectedGeneration = std::nullopt)'),
    (b'const auto      current = m_leases.Find(a_key.scancode);\n'
     b'\t\t\t\tif (!current) {',
     b'const auto      current = m_leases.Find(a_key.scancode);\n'
     b'\t\t\t\tif (a_expectedGeneration && (!current || current->generation != *a_expectedGeneration))\n'
     b'\t\t\t\t\tthrow ToolError(409, "Expected keyboard hold generation is no longer held");\n'
     b'\t\t\t\tif (!current) {'),
    (b'throw ToolError(503, "keyboard press cancelled by game load");\n'
     b'\t\t\t\t\tauto* queue = RE::BSInputEventQueue::GetSingleton();',
     b'throw ToolError(503, "keyboard press cancelled by game load");\n'
     b'\t\t\t\t\tif (a_down && NowMs() >= a_lease.expiresAtMs)\n'
     b'\t\t\t\t\t\tthrow ToolError(409, "keyboard hold expired before its first input poll");\n'
     b'\t\t\t\t\tauto* queue = RE::BSInputEventQueue::GetSingleton();'),
    (b'return KeyboardManager::Get().Up(ParseKey(a_args), owner,\n'
     b'\t\t\t\t\ta_ctx.internal && BooleanArgument(a_args, "force", false));',
     b'return KeyboardManager::Get().Up(ParseKey(a_args), owner,\n'
     b'\t\t\t\t\ta_ctx.internal && BooleanArgument(a_args, "force", false), "request", ExpectedGeneration(a_args));'),
    (b'{ "force", json{ { "type", "boolean" }, { "description", "internal cleanup only; external true is rejected" } } },',
     b'{ "expectedGeneration", json{ { "type", "integer" }, { "minimum", 1 }, '
     b'{ "description", "up: release only this exact owned keyboard hold generation" } } },\n'
     b'\t\t\t\t\t\t\t\t{ "force", json{ { "type", "boolean" }, '
     b'{ "description", "internal cleanup only; external true is rejected" } } },'),
)


def _patch(original, pinned, edits, name):
    lf = original.replace(b'\r\n', b'\n')
    if lf != pinned.replace(b'\r\n', b'\n') or (b'\r\n' in original and original != lf.replace(b'\n', b'\r\n')):
        raise ValueError(f'DevBench {name} differs from its exact input')
    output = lf
    for before, after in edits:
        if output.count(before) != 1:
            raise ValueError(f'DevBench {name} Inventory patch seam is unavailable')
        output = output.replace(before, after, 1)
    return output.replace(b'\n', b'\r\n') if b'\r\n' in original else output


def prepare(source, apply=False):
    source = Path(source).resolve()
    if source.is_relative_to(ROOT):
        raise ValueError('Dependency source must stay outside Skyrim Autotest Git')

    def git(directory, *args):
        return subprocess.check_output(['git', '-C', str(directory), *args])

    if Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != source:
        raise ValueError('Provide the external DevBench source checkout root')
    if git(source, 'rev-parse', 'HEAD').decode().strip() != DEV_BENCH:
        raise ValueError('Exact DevBench 1.36 commit required')
    if git(source / 'lib/commonlibsse-ng', 'rev-parse', 'HEAD').decode().strip() != COMMON_LIB:
        raise ValueError('Exact CommonLib commit required')

    originals = {}
    patched = {}
    for name, edits in [('Tools.cpp', TOOLS_EDITS), ('KeyboardInput.cpp', KEYBOARD_EDITS)]:
        path = source / 'src' / name
        originals[path] = path.read_bytes()
        patched[path] = _patch(originals[path], git(source, 'show', f'{DEV_BENCH}:src/{name}'), edits, name)
    payload = {source / 'src' / name: (MAIN / 'native/devbench' / name).read_bytes()
               for name in INVENTORY_SOURCE}
    temporary = {path: path.with_name(path.name + '.inventory-menu.tmp') for path in patched}
    if any(path.exists() for path in (*payload, *temporary.values())):
        raise ValueError('Probe staging files already exist in the external checkout')
    if apply:
        pending = {**payload, **{temporary[path]: data for path, data in patched.items()}}
        for path, data in pending.items():
            with path.open('xb') as stream:
                stream.write(data)
        if any(path.read_bytes() != data for path, data in originals.items()):
            raise ValueError('DevBench source changed during staging')
        for path, staged in temporary.items():
            staged.replace(path)
    return {'devBenchCommit': DEV_BENCH, 'commonLibCommit': COMMON_LIB, 'applied': apply,
            'beforeSha256': {str(path.relative_to(source)): hashlib.sha256(data).hexdigest()
                             for path, data in originals.items()},
            'stagedSha256': {str(path.relative_to(source)): hashlib.sha256(data).hexdigest()
                             for path, data in {**patched, **payload}.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    arguments = parser.parse_args()
    print(json.dumps(prepare(arguments.source, arguments.apply), indent=2))
