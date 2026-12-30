"""Build a portable ZIP and standards-compliant wheel with the Python stdlib."""
import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tomllib
import zipfile

if __package__:
    from .source_layout import CHECKOUT, DEV, MAIN, ROOT, POLYGON, POLYGON_TEST, SE_MAIN, SE_TEST, VR_MAIN, VR_TEST, portable_doc, source
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from source_layout import CHECKOUT, DEV, MAIN, ROOT, POLYGON, POLYGON_TEST, SE_MAIN, SE_TEST, VR_MAIN, VR_TEST, portable_doc, source

VERSION = tomllib.loads(source('pyproject.toml').read_text(encoding='utf-8'))['project']['version']
INFO = 'skyrim_autotest-' + VERSION + '.dist-info'

def package_member(regular, clean, supported):
    return 1 if (regular == 1 and clean == 1 and supported == 1) else 0


def package_files():
    return sorted(
        p for p in (MAIN / 'skyrim_autotest').rglob('*')
        if package_member(
            p.is_file(),
            '__pycache__' not in p.parts,
            p.suffix in ('.py', '.h', '.json', '.md'),
        ) == 1
    )

def write_archive(path, entries, *, exclusive=False):
    with zipfile.ZipFile(path, 'x' if exclusive else 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            info = zipfile.ZipInfo(name, (2026, 10, 4, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or any((p / '.git').exists() for p in [output, *output.parents]):
        raise ValueError('Build output must be outside Git and this distribution')
    output.mkdir(parents=True, exist_ok=True)
    wheel_entries = {p.relative_to(MAIN).as_posix(): p.read_bytes() for p in package_files()}
    entries = dict(wheel_entries)
    for name in ('README.md', 'LICENSE', 'dependencies.json', 'run.py', 'pyproject.toml'):
        entries[name] = source(name).read_bytes()
    if CHECKOUT:
        entries['README.md'] = (entries['README.md'].replace(b'development/common/src/main/', b'')
                                .replace(b'development/tools/build/', b'')
                                .replace(b'development/tools/', b'tools/').replace(b'development/docs/', b'docs/')
                                .replace(b'development/plugins/', b'plugins/'))
    for name in ('tests/fixtures/vr13b-exit-observations.json', 'tools/native/devbench_136_arraydecode.xmake.lua',
                 'tools/native/sdk-lock.json',
                 'tools/native/owned_snapshot_example.xmake.lua', 'tools/native/owned_snapshot_example.lock',
                 'tools/native/vr_original_capture.xmake.lua', 'tools/native/vr_original_capture.lock',
                 'tools/native/vr_inventory_selection.xmake.lua', 'tools/native/vr_inventory_selection.lock'):
        entries[name] = source(name).read_bytes()
    allowed = {'docs': {'.md'}, 'tests': {'.py', '.cpp', '.h'}, 'tools': {'.py', '.cpp', '.h'},
               'native': {'.cpp', '.h', '.inl', '.psc'}, 'integrations': {'.js'}, 'agent-kit': {'.txt', '.md', '.json'}}
    trees = [(folder, source(folder), suffixes) for folder, suffixes in allowed.items()]
    # Keep the reviewed SDK and examples in the developer kits only. Never collect
    # arbitrary projects, generated manifests or local toolchain settings.
    observers = ('plugins/havok', 'plugins/cbpc', 'plugins/fsmp', 'plugins/geometry')
    for name in ('plugin-sdk/plugin.py', 'plugins/NOTICE.md', *(folder + '/plugin.json' for folder in observers)):
        entries[name] = (DEV / name).read_bytes()
    for folder in ('plugin-sdk', *observers, 'plugins/physics-evidence'):
        trees.append((folder + '/src', DEV / folder / 'src', {'.py', '.cpp', '.h', '.md'}))
    if CHECKOUT:
        trees.extend([('native', SE_MAIN / 'native', allowed['native']),
                      ('tests', SE_TEST / 'tests', allowed['tests']),
                      ('native', VR_MAIN / 'native', allowed['native']),
                      ('tests', VR_TEST / 'tests', allowed['tests']),
                      ('tools/polygon', POLYGON, {'.py'}),
                      ('tools/polygon', POLYGON_TEST, {'.py'})])
    for folder, base, suffixes in trees:
        for p in base.rglob('*'):
            if not p.is_file() or '__pycache__' in p.parts or p.suffix not in suffixes:
                continue
            if folder == 'tools' and p.is_relative_to(base / 'build'):
                continue
            name = folder + '/' + p.relative_to(base).as_posix()
            if name in entries:
                raise ValueError('Duplicate portable member: ' + name)
            raw = p.read_bytes()
            entries[name] = portable_doc(raw) if folder == 'docs' else raw
    # Keep operator assets with the Python modules. Never include live stand data.
    for name in ('tools/polygon/board.html', 'tools/polygon/LICENSE', 'tools/polygon/README.md',
                 'tools/polygon/host-config.example.json', 'docs/polygon-archive.txt'):
        entries[name] = source(name).read_bytes()
    if CHECKOUT:
        entries['tools/polygon/README.md'] = entries['tools/polygon/README.md'].replace(b'(../../../docs/', b'(../../docs/')
    for guide in (POLYGON / 'docs').glob('*.md'):
        entries['tools/polygon/docs/' + guide.name] = guide.read_bytes()
    portable = output / ('skyrim-autotest-' + VERSION + '-portable.zip')
    write_archive(portable, entries)
    kit_entries = dict(entries)
    for name in ('START-HERE.md', 'PROMPT.txt', 'test-plan.example.json'):
        kit_entries[name] = (MAIN / 'agent-kit' / name).read_bytes()
    kit = output / ('skyrim-autotest-' + VERSION + '-agent-kit.zip')
    write_archive(kit, kit_entries)
    # wheel_entries already holds the pristine package map built above.
    wheel_entries[INFO+'/METADATA'] = ('Metadata-Version: 2.1\nName: skyrim-autotest\nVersion: '+VERSION+'\nSummary: Bounded Skyrim SE and VR tests with independent recovery\nRequires-Python: >=3.11\nLicense: MIT\n\n').encode()
    wheel_entries[INFO+'/WHEEL'] = b'Wheel-Version: 1.0\nGenerator: skyrim-autotest-stdlib-builder\nRoot-Is-Purelib: true\nTag: py3-none-any\n'
    wheel_entries[INFO+'/entry_points.txt'] = b'[console_scripts]\nskyrim-autotest = skyrim_autotest.cli:main\n'
    wheel_entries[INFO+'/licenses/LICENSE'] = (ROOT/'LICENSE').read_bytes()
    for p in (DEV/'docs').glob('*.md'):
        wheel_entries['skyrim_autotest/docs/' + p.name] = entries['docs/' + p.name].replace(
            b'(../skyrim_autotest/examples/', b'(../examples/')
    for p in (MAIN/'integrations').glob('*.js'):
        wheel_entries['skyrim_autotest/integrations/' + p.name] = p.read_bytes()
    # Keep wheel-only documentation outside the executor root source catalogue.
    wheel_entries['skyrim_autotest/docs/dependencies.json'] = entries['dependencies.json']
    for p in (MAIN / 'agent-kit').iterdir():
        if p.is_file() and p.suffix in ('.txt', '.md', '.json'):
            wheel_entries['skyrim_autotest/agent-kit/' + p.name] = p.read_bytes()
    record = io.StringIO(newline='')
    writer = csv.writer(record)
    for name, data in sorted(wheel_entries.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b'=').decode()
        writer.writerow([name,'sha256='+digest,str(len(data))])
    writer.writerow([INFO+'/RECORD','',''])
    wheel_entries[INFO+'/RECORD'] = record.getvalue().encode()
    wheel = output / ('skyrim_autotest-' + VERSION + '-py3-none-any.whl')
    write_archive(wheel, wheel_entries)
    manifest = {'schemaVersion':1,'version':VERSION,'pythonRuntimeDependencies':[], 'artifacts':[{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'size':p.stat().st_size} for p in (portable,wheel,kit)], 'sourceFiles':{name:hashlib.sha256(data).hexdigest() for name,data in sorted(entries.items())}}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'output':str(output), 'artifacts':manifest['artifacts']},indent=2))

if __name__ == '__main__':
    main()
