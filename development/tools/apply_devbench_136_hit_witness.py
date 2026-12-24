"""Stage the bounded hit witness in a disposable, pinned DevBench 1.36 checkout.

Default is read-only review. --apply changes external source only; this recipe
never builds, deploys, installs, configures a game or queries a live provider.
Apply to stock Tools.cpp/main.cpp before any other recipe that changes them.
The independent CommonLib decoder repair is compatible and remains untouched.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess

if __package__:
    from . import apply_devbench_136_arraydecode as safety
else:
    import apply_devbench_136_arraydecode as safety


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT
DEV_BENCH = 'cb0c0a9898f656e6df9697570026e7ef2705c44f'
COMMON_LIB = 'abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7'
SUBMODULES = {**safety.SUBMODULES}
PAYLOADS = ('EngineHitWitness.h', 'EngineHitWitness.cpp', 'EngineHitBuffer.h')
TOOLS_EDITS = (
    (b'#include "Tools.h"\n', b'#include "Tools.h"\n#include "EngineHitWitness.h"\n'),
    (b'\t\tRegisterInputTool(a_registry, a_events);\n',
     b'\t\tRegisterInputTool(a_registry, a_events);\n\t\tEngineHitWitness::Register(a_registry);\n'),
)
MAIN_EDITS = (
    (b'#include "GameEvents.h"\n', b'#include "GameEvents.h"\n#include "EngineHitWitness.h"\n'),
    (b'\tvoid OnMessage(SKSE::MessagingInterface::Message* a_msg)\n\t{\n'
     b'\t\tif (!a_msg)\n\t\t\treturn;\n',
     b'\tvoid OnMessage(SKSE::MessagingInterface::Message* a_msg)\n\t{\n'
     b'\t\tif (!a_msg)\n\t\t\treturn;\n\t\tdvb::EngineHitWitness::OnMessage(a_msg);\n'),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _patch(original, pinned, edits, name):
    text = safety.canonical(original)
    if text != safety.canonical(pinned):
        raise ValueError(f'DevBench {name} differs from its exact pinned input')
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError(f'DevBench {name} hit-witness seam is unavailable or ambiguous')
        text = text.replace(before, after, 1)
    return safety.original_eol(text, original)


def prepare(path, devbench_commit=DEV_BENCH):
    source = safety.external_source(path)

    def git(directory, *args):
        return subprocess.check_output(['git', '-C', str(directory), *args],
                                       stderr=subprocess.PIPE, timeout=30)

    if Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != source:
        raise ValueError('Provide the independent disposable DevBench checkout root')
    if git(source, 'remote', 'get-url', 'origin').decode().strip() != 'https://github.com/alandtse/devbench.git':
        raise ValueError('Unexpected official DevBench remote')
    for relative, expected in {'.': devbench_commit, **SUBMODULES}.items():
        if git(source / relative, 'rev-parse', 'HEAD').decode().strip() != expected:
            raise ValueError('Exact pinned source commit required: ' + relative)
    inputs, outputs = {}, {}
    for name, edits in (('Tools.cpp', TOOLS_EDITS), ('main.cpp', MAIN_EDITS)):
        target = source / 'src' / name
        if target.is_symlink() or not target.resolve().is_relative_to(source):
            raise ValueError('Source file escapes disposable checkout')
        inputs[target] = target.read_bytes()
        outputs[target] = _patch(inputs[target], git(source, 'show', f'{devbench_commit}:src/{name}'), edits, name)
    for name in PAYLOADS:
        owned = MAIN / 'native/devbench' / name
        if owned.is_symlink() or not owned.is_file():
            raise ValueError('Owned hit-witness source unavailable: ' + name)
        outputs[source / 'src' / name] = owned.read_bytes()
    receipt = source.parent / 'hit-witness-staging.json'
    for target in [*outputs, receipt]:
        if target.is_symlink() or (target != receipt and not target.resolve().is_relative_to(source)):
            raise ValueError('Hit-witness output escapes disposable checkout')
        if target not in inputs and target.exists():
            raise ValueError('Hit-witness staging output already exists; never overwrite or replay')
    result = {'schemaVersion': 1, 'source': str(source), 'devBenchCommit': devbench_commit,
              'commonLibCommit': COMMON_LIB, 'submodules': SUBMODULES,
              'gameValidated': False, 'installedFilesChanged': False, 'buildPerformed': False,
              'beforeSha256': {str(p.relative_to(source)): digest(data) for p, data in inputs.items()},
              'stagedSha256': {str(p.relative_to(source)): digest(data) for p, data in outputs.items()}}
    return source, inputs, outputs, receipt, result


def apply(path):
    return stage(prepare(path))


def stage(plan):
    """Persist an exclusive, reversible external-source staging plan."""
    source, inputs, outputs, receipt, result = plan
    state = {**result, 'applied': False, 'completed': False, 'operations': [], 'rollback': []}
    handles, attempted = {}, []
    with ExitStack() as leases:
        for target, original in inputs.items():
            handles[target] = leases.enter_context(safety.exclusive_file(target))
            if safety.contents(handles[target]) != original:
                raise ValueError('Source changed before native staging')
        safety.checkpoint(receipt, state, initial=True)
        try:
            # Stage/verify new sources before changing either existing translation unit.
            for target in [*[p for p in outputs if p not in inputs], *inputs]:
                state['operations'].append({'path': str(target.relative_to(source)), 'state': 'pending'})
                safety.checkpoint(receipt, state)
                if target not in handles:
                    handles[target] = leases.enter_context(safety.exclusive_file(target, create=True))
                attempted.append(target)
                safety.write_checked(target, handles[target], inputs.get(target, b''), outputs[target])
                state['operations'][-1]['state'] = 'verified'
                safety.checkpoint(receipt, state)
            state.update(applied=True, completed=True)
            safety.checkpoint(receipt, state)
        except BaseException as error:
            state['errorType'] = type(error).__name__
            for target in reversed(attempted):
                if target not in inputs:
                    continue  # New-source evidence stays in this failed disposable candidate.
                rollback = {'path': str(target.relative_to(source))}
                try:
                    current = safety.contents(handles[target])
                    if current == outputs[target]:
                        safety.write_checked(target, handles[target], current, inputs[target])
                        rollback['state'] = 'restored-original'
                    elif current == inputs[target]:
                        rollback['state'] = 'unchanged'
                    else:
                        rollback['state'] = 'foreign-bytes-preserved'
                except BaseException as rollback_error:
                    rollback.update(state='rollback-unconfirmed', errorType=type(rollback_error).__name__)
                state['rollback'].append(rollback)
            safety.checkpoint(receipt, state)
            raise
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.apply:
        result = apply(args.source)
    else:
        _, _, _, receipt, result = prepare(args.source)
        result.update(reviewOnly=True, writesPerformed=False, receipt=str(receipt))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
