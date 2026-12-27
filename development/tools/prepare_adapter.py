"""Assemble a disposable developer runner from explicit trusted source checkouts.

No directory scanning for third-party modules. No access to MO2 or its VFS.
"""
import argparse
import ast
import re
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from source_layout import BUILD, DEV, MAIN, SE_TEST, TEST, VR_TEST

ADAPTERS = ('claw', 'speech', 'vrik', 'body')  # Existing command-line aliases.
_NAME = re.compile(r'[a-z][a-z0-9_]{0,63}')


def _source(root, filename):
    path = (root / filename).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError('Test plugin source outside the selected checkout: ' + str(path))
    return path.read_bytes()


def descriptor(root):
    """Only the literal header selects sources. No plugin code executes during assembly."""
    script = _source(root, 'plugin.py')
    matches = [node for node in ast.parse(script).body if isinstance(node, ast.Assign)
               and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
               and node.targets[0].id == 'PLUGIN']
    if len(matches) != 1:
        raise ValueError('Expected one literal PLUGIN declaration in ' + str(root))
    spec = ast.literal_eval(matches[0].value)
    if (type(spec) is not dict or set(spec) - {'id', 'requires', 'modules'}
            or type(spec.get('modules')) is not list or type(spec.get('requires', [])) is not list
            or any(type(k) is not str or not _NAME.fullmatch(k)
                   for k in [spec.get('id'), *spec['modules'], *spec.get('requires', [])])
            or len(set(spec['modules'])) != len(spec['modules']) or spec['id'] in spec.get('requires', [])):
        raise ValueError('Invalid test plugin descriptor in ' + str(root))
    return spec, script


def prepare(output, adapters):
    output = output.resolve()
    if not adapters or output.exists() or not output.parent.is_dir():
        raise ValueError('Select adapters and a new output under an existing directory')
    source = (MAIN / 'skyrim_autotest').resolve()
    if output.is_relative_to(source) or any(output.is_relative_to(p.resolve()) for p in adapters.values()):
        raise ValueError('Build outside the executor and test plugin sources')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / 'test-runner'
        package = stage / source.name
        shutil.copytree(source, package, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('run.py', 'dependencies.json'):
            shutil.copyfile(BUILD / name, stage / name)
        manifest = {}
        def install(key, module, data):
            file = module + '.py'
            compile(data, file, 'exec')
            target = package / file
            if target.exists() or (package / module).exists():
                raise ValueError('Test plugin module collision: ' + module)
            with target.open('xb') as stream:
                stream.write(data)
            manifest[file] = {'adapter': key, 'sha256': hashlib.sha256(data).hexdigest()}

        names = []
        for key, root in sorted(adapters.items()):
            spec, script = descriptor(root)
            if key != spec['id']:
                raise ValueError('Expected the ' + key + ' plugin in ' + str(root))
            if missing := set(spec.get('requires', ())) - adapters.keys():
                raise ValueError(key + ' also requires ' + ', '.join(sorted(missing)))
            names.append('_test_' + key)
            install(key, names[-1], script)
            for module in spec['modules']:
                install(key, module, _source(root, 'adapter/' + module + '.py'))
        install('executor', '_adapter_index', ('PLUGINS = ' + repr(tuple(names)) + '\n').encode('ascii'))
        (stage / 'test-sources.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
        stage.rename(output)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ADAPTERS:
        parser.add_argument('--' + name, type=Path, help='Trusted directory containing adapter/ and checks/')
    parser.add_argument('--plugin', action='append', type=Path, default=[], help='Explicit trusted plugin root (repeatable)')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--check', action='store_true', help='Run the selected offline checks after assembly')
    options = vars(parser.parse_args())
    check = options.pop('check')
    output = options.pop('output')
    additional = options.pop('plugin')
    selected = {k: v for k, v in options.items() if v}
    for root in additional:
        key = descriptor(root)[0]['id']
        if key in selected:
            parser.error('Duplicate test plugin: ' + key)
        selected[key] = root
    print(json.dumps(prepare(output, selected), indent=2))
    if check:
        import unittest
        checks = [root.resolve() / 'checks' for root in selected.values()]
        sys.path[:0] = [str(p) for p in dict.fromkeys((
            output.resolve(), *checks, DEV, TEST, TEST / 'tests', SE_TEST / 'tests', VR_TEST / 'tests',
        ))]
        from skyrim_autotest import legacy_adapters
        legacy_adapters.selectors()
        names = []
        for directory in checks:
            cases = sorted(directory.glob('test_*.py'))
            if not cases or any(not file.resolve().is_relative_to(directory.parent) for file in cases):
                raise ValueError('Missing or external test plugin checks: ' + str(directory))
            names.extend(file.stem for file in cases)
        if len(names) != len(set(names)):
            raise ValueError('Ambiguous test plugin check names')
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        raise SystemExit(int(not unittest.TextTestRunner().run(suite).wasSuccessful()))
