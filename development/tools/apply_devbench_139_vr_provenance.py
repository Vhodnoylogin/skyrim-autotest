"""Stage read-only VR driver provenance on a disposable DevBench 1.39.0 build.

Review is read-only by default. Apply stages source files and a receipt; build
and live qualification are separate.
"""

import argparse
import json
from pathlib import Path
import subprocess

if __package__:
    from .source_layout import source as member
    from . import apply_devbench_136_arraydecode as safety
    from .apply_devbench_136_hit_witness import stage
else:
    from source_layout import source as member
    import apply_devbench_136_arraydecode as safety
    from apply_devbench_136_hit_witness import stage


COMMIT = safety.RELEASES['1.39.0'][0]
VR = 'src/VRInput.cpp'
INPUT = 'src/KeyboardInput.cpp'
HEADER = 'lib/commonlibsse-ng/extern/openvr/headers/openvr.h'
OWNED = 'src/AutotestVRDeviceProvenance.inl'
CONTRACT = 'devbench.input.vrProvenance/1'
DRIVER_CONTRACT = 'devbench.input.vrDriverProvenance/1'
BEFORE = {
    VR: '7a4d65a2249f01878af6ab937c409eeff053c721473d4890ce8605636d5421b4',
    INPUT: '508c64683ffb55dac6d847e6bac4a7bbc9e294c19d540c358de18232719aa5e0',
    HEADER: '0ffc25d09ddb50c78a56f15cc48fc724c55d1f4d06fd2ca009c9f985158e7f8c',
}


def replace_once(data, before, after):
    if data.count(before) != 1:
        raise ValueError('Missing or ambiguous VR provenance staging boundary')
    return data.replace(before, after, 1)


def transform_vr(data):
    edits = (
        (b'#include <chrono>\n',
         b'#include <chrono>\n#include <bit>\n#include <cmath>\n#include <bcrypt.h>\n'),
        (b'\nnamespace dvb\n', b'\n#pragma comment(lib, "bcrypt.lib")\n\nnamespace dvb\n'),
        (b'\t\tjson ObservePhysicalTrackedSet()\n',
         b'#include "AutotestVRDeviceProvenance.inl"\n\n\t\tjson ObservePhysicalTrackedSet()\n'),
        (b'\t\t\t{ "timing", "steadyMillisecondsFromSequenceStart" },\n',
         b'\t\t\t{ "provenance", json{ { "contract", kProvenanceContract },\n'
         b'\t\t\t\t{ "device", kDevice }, { "action", "observeProvenance" },\n'
         b'\t\t\t\t{ "readOnly", true }, { "nonce", "32-lowercase-hex" },\n'
         b'\t\t\t\t{ "available", REL::Module::IsVR() },\n'
         b'\t\t\t\t{ "ready", g_vrReady.load(std::memory_order_acquire) } } },\n'
         b'\t\t\t{ "driverProvenance", json{ { "contract", kDriverProvenanceContract },\n'
         b'\t\t\t\t{ "device", kDevice }, { "action", kDriverProvenanceAction },\n'
         b'\t\t\t\t{ "readOnly", true }, { "nonce", "32-lowercase-hex" },\n'
         b'\t\t\t\t{ "available", REL::Module::IsVR() },\n'
         b'\t\t\t\t{ "ready", g_vrReady.load(std::memory_order_acquire) } } },\n'
         b'\t\t\t{ "timing", "steadyMillisecondsFromSequenceStart" },\n'),
        (b'\t\t\tif (action == "reachStatus")\n',
         b'\t\t\tif (action == "observeProvenance" || action == kDriverProvenanceAction)\n'
         b'\t\t\t\treturn ObserveTrackedSetProvenance(a_args);\n'
         b'\t\t\tif (action == "reachStatus")\n'),
        (b'g_vrReady.store(ready, std::memory_order_relaxed);',
         b'g_vrReady.store(ready, std::memory_order_release);'),
    )
    for before, after in edits:
        data = replace_once(data, before, after)
    return data


def transform_input(data):
    data = replace_once(data,
        b'"stop", "releaseAll", "reach", "reachStatus", "reachStop" })',
        b'"stop", "releaseAll", "reach", "reachStatus", "reachStop", "observeProvenance", "observeDriverProvenance" })')
    return replace_once(data,
        b'\t\t\t\t\t\t\t\t{ "durationMs", json{',
        b'\t\t\t\t\t\t\t\t{ "nonce", json{ { "type", "string" }, { "pattern", "^[0-9a-f]{32}$" }, '
        b'{ "description", "vrTrackedSet provenance: caller-supplied correlation nonce" } } },\n'
        b'\t\t\t\t\t\t\t{ "driver", json{ { "type", "string" }, { "pattern", "^[a-z][a-z0-9_]{0,31}$" }, '
        b'{ "description", "vrTrackedSet observeDriverProvenance: exact registered non-null driver name" } } },\n'
        b'\t\t\t\t\t\t\t\t{ "durationMs", json{')


def git(repository, *args):
    return subprocess.check_output(
        ['git', '-C', str(repository), *args], stderr=subprocess.PIPE, timeout=30)


def prepare(path):
    source = safety.external_source(path)
    if git(source, 'remote', 'get-url', 'origin').decode().strip() != \
            'https://github.com/alandtse/devbench.git':
        raise ValueError('Unexpected official DevBench remote')
    for relative, commit in {'.': COMMIT, **safety.SUBMODULES}.items():
        checkout = source / relative
        if (Path(git(checkout, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != checkout
                or git(checkout, 'rev-parse', 'HEAD').decode().strip() != commit):
            raise ValueError('Exact pinned DevBench checkout required: ' + relative)

    target = source / OWNED
    receipt = source.parent / 'devbench-139-vr-provenance.json'
    for output in (target, receipt):
        if output.exists() or output.is_symlink() or output.resolve() != output:
            raise ValueError('Unsafe VR provenance output or staging already attempted: ' + str(output))

    preimages = {}
    for relative, expected in BEFORE.items():
        file = source / relative
        if file.is_symlink() or file.resolve() != file or not file.is_file():
            raise ValueError('Unsafe VR provenance input: ' + relative)
        preimages[file] = file.read_bytes()
        if safety.digest(safety.canonical(preimages[file])) != expected:
            raise ValueError('Unexpected VR provenance input bytes: ' + relative)

    edits = {source / VR: transform_vr, source / INPUT: transform_input}
    inputs = {file: preimages[file] for file in edits}
    original = {file.relative_to(source).as_posix(): safety.digest(data)
                for file, data in preimages.items()}
    outputs = {file: safety.original_eol(edits[file](safety.canonical(data)), data)
               for file, data in inputs.items()}
    outputs[target] = member('native/devbench/VRDeviceProvenance.inl').read_bytes()
    result = {
        'schemaVersion': 1, 'source': str(source), 'devBenchVersion': '1.39.0',
        'devBenchCommit': COMMIT, 'submodules': safety.SUBMODULES, 'contract': CONTRACT,
        'driverContract': DRIVER_CONTRACT,
        'beforeSha256': original,
        'stagedSha256': {file.relative_to(source).as_posix(): safety.digest(data)
                         for file, data in outputs.items()},
        'installedFilesChanged': False, 'gameValidated': False, 'buildPerformed': False,
    }
    return source, inputs, outputs, receipt, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    plan = prepare(args.source)
    result = stage(plan) if args.apply else {**plan[-1], 'reviewOnly': True, 'receipt': str(plan[-2])}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
