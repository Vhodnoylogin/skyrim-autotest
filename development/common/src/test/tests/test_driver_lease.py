"""Compile and exercise the actual driver protocol in a private PROGRAMDATA."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root if (root / 'skyrim_autotest').is_dir() else root.parent / 'main'))


def headers(runtime):
    from skyrim_autotest import vr_driver

    receipt, _ = vr_driver.external_payload(runtime)
    stage = Path(receipt['buildDirectory'])
    if stage.parent != runtime / vr_driver.EXTERNAL or not stage.name.startswith('stage-'):
        raise ValueError('Expected the original driver build directory under this runtime')
    names = {'openvr_driver.h': 'sdkHeaderSha256',
             **{name: key for name, key in vr_driver.INPUTS.items() if name.endswith('.h')}}
    return {name: vr_driver.read_pinned(runtime, f'{vr_driver.EXTERNAL}{stage.name}/{name}',
                                        vr_driver.BUILD[key]) for name, key in names.items()}


def exercise(runtime):
    from skyrim_autotest import build_driver

    inputs = headers(runtime)
    _, compiler, env = build_driver._compiler()
    with tempfile.TemporaryDirectory(prefix='driver-lease-', dir=runtime) as name:
        directory = Path(name)
        env.update(PROGRAMDATA=name, TEMP=name, TMP=name)
        source = Path(__file__).with_name('test_driver_protocol_v2.cpp')
        for filename, raw in inputs.items():
            (directory / filename).write_bytes(raw)
        (directory / source.name).write_bytes(source.read_bytes())
        exe = directory / 'lease-test.exe'
        subprocess.run([compiler, '/nologo', '/std:c++17', '/EHsc', '/I.', source.name, '/Fe:' + exe.name],
                       cwd=directory, env=env, check=True, timeout=90)
        subprocess.run([exe], cwd=directory, env=env, check=True, timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--config', type=Path)
    target.add_argument('--runtime', type=Path, help='Original runtime used by build-driver')
    args = parser.parse_args()
    if args.config:
        from skyrim_autotest.config import load
        runtime = Path(load(args.config)['runtime'])
    else:
        runtime = args.runtime
    exercise(runtime.resolve(strict=True))


if __name__ == '__main__':
    main()
