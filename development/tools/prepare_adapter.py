"""Assemble a disposable developer runner from explicit trusted source checkouts.

No directory scanning for third-party modules. No access to MO2 or its VFS.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_layout import BUILD, DEV, MAIN, SE_TEST, TEST, VR_TEST

ADAPTERS = {
    'claw': 'preset_domain morph_session morph_analysis morph_qualification matrix_evaluator matrix_lifecycle human_provider_config manual_scene',
    'speech': 'speech_domain',
    'vrik': 'native14 native14_cli native14_live body_scene body_stroke slot_outputs',
    'body': 'subject_state potion_fixture',
}


def prepare(output, adapters):
    output = output.resolve()
    if not adapters or output.exists() or not output.parent.is_dir():
        raise ValueError('Select adapters and a new output under an existing directory')
    if 'body' in adapters and 'vrik' not in adapters:
        raise ValueError('The body-slots consumer fixture needs --vrik too')
    source = (MAIN / 'skyrim_autotest').resolve()
    if output.is_relative_to(source):
        raise ValueError('Build outside the executor package')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'test-runner'
        package = stage / source.name
        shutil.copytree(source, package, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('run.py', 'dependencies.json'):
            shutil.copyfile(BUILD / name, stage / name)
        manifest = {}
        for key, root in adapters.items():
            for module in ADAPTERS[key].split():
                file = module + '.py'
                data = (root / 'adapter' / file).read_bytes()
                compile(data, file, 'exec')
                with (package / file).open('xb') as stream:
                    stream.write(data)
                manifest[file] = {'adapter': key, 'sha256': hashlib.sha256(data).hexdigest()}
        (stage / 'test-sources.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        stage.rename(output)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ADAPTERS:
        parser.add_argument('--' + name, type=Path, help='Trusted directory containing adapter/ and checks/')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--check', action='store_true', help='Run the selected offline checks after assembly')
    options = vars(parser.parse_args())
    check = options.pop('check')
    output = options.pop('output')
    selected = {k: v for k, v in options.items() if v}
    print(json.dumps(prepare(output, selected), indent=2))
    if check:
        import unittest
        checks = [root.resolve() / 'checks' for root in selected.values()]
        sys.path[:0] = [str(p) for p in dict.fromkeys((
            output.resolve(), *checks, DEV, TEST, TEST / 'tests', SE_TEST / 'tests', VR_TEST / 'tests',
        ))]
        names = [path.stem for directory in checks for path in sorted(directory.glob('test_*.py'))]
        if not names or len(names) != len(set(names)):
            raise ValueError('No checks or ambiguous check names')
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        raise SystemExit(int(not unittest.TextTestRunner().run(suite).wasSuccessful()))
