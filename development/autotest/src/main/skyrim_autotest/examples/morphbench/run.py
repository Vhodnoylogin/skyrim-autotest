"""Optional offline companion for a separately installed, pinned Morphbench CLI."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile


EXTENSION = 'morphbench.offline'
VERSION = 1
APP_MANIFEST = 'application-manifest.json'
RUNTIME_MANIFEST = 'launcher/runtime-manifest.json'
SETTINGS = 'app/morphbench.json'
PIN_FILES = {'applicationManifestSha256': APP_MANIFEST, 'runtimeManifestSha256': RUNTIME_MANIFEST,
             'settingsSha256': SETTINGS}
MESH_LIMIT = 128 * 1024**2
RESULT_LIMIT = 8 * 1024**2
_SHA256 = re.compile(r'[a-f0-9]{64}\Z')
_UNSAFE_COMPONENT = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_DEVICE = re.compile(r'(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z', re.I)


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _sha(value):
    return type(value) is str and _SHA256.fullmatch(value) is not None


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, 'Duplicate JSON key')
        result[key] = value
    return result


def _constant(value):
    raise ValueError('Nonfinite JSON constant')


def _finite_number(value):
    number = float(value)
    _require(math.isfinite(number), 'Nonfinite JSON number')
    return number


def _json(data):
    return json.loads(data.decode('utf-8-sig'), object_pairs_hook=_pairs, parse_constant=_constant,
                      parse_float=_finite_number)


def _relative(value):
    _require(type(value) is str and 0 < len(value) <= 512 and all(
        part and not _UNSAFE_COMPONENT.search(part) and part == part.rstrip(' .')
        and not _DEVICE.fullmatch(part.partition('.')[0].rstrip(' ')) for part in value.split('/')),
        'Unsafe relative file path')
    return PurePosixPath(value)


def _entry(path, *, directory=False):
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        expected = stat.S_ISDIR if directory or component != path else stat.S_ISREG
        _require(expected(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                 'Use ordinary files and directories without links or reparse points')
    return info


def _raise_walk_error(error):
    raise error


def _stamp(stat_result):
    return stat_result.st_dev, stat_result.st_ino, stat_result.st_size, stat_result.st_mtime_ns


def _file(path, limit, *, expected=None, copy_to=None, contents=False):
    info = _entry(path)
    _require(info.st_size <= limit, 'File exceeds its input or evidence bound')
    stamp = _stamp(info)
    count = 0
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        _require(_stamp(os.fstat(stream.fileno())) == stamp, 'Opened file differs from its original identity')
        if contents:
            data = stream.read(limit + 1)
            count = len(data)
            digest.update(data)
        else:
            while chunk := stream.read(1024 * 1024):
                count += len(chunk)
                _require(count <= limit, 'File grew beyond its original bound')
                digest.update(chunk)
                if copy_to is not None:
                    copy_to.write(chunk)
        _require(count == info.st_size and _stamp(os.fstat(stream.fileno())) == stamp
                 and _stamp(path.lstat()) == stamp, 'File changed during the read')
    actual = digest.hexdigest()
    _require(expected is None or actual == expected, 'File differs from its approved SHA-256')
    return (data if contents else None), actual


def _manifest(root, path, kind):
    raw, sha = _file(root / path, RESULT_LIMIT, contents=True)
    value = _json(raw)
    _require(type(value) is dict and value.get('name') == 'morphbench' and value.get('kind') == kind
             and type(value.get('schemaVersion')) is int and value['schemaVersion'] in (1, 2)
             and type(value.get('files')) is dict and 1 <= len(value['files']) <= 2048,
             'Unsupported Morphbench package manifest')
    return value, sha


def inspect_tool(root, approved=None):
    """Identify and verify the structured app, embedded Python and vendor runtime."""
    _entry(root, directory=True)
    app, app_sha = _manifest(root, APP_MANIFEST, 'application')
    runtime, runtime_sha = _manifest(root, RUNTIME_MANIFEST, 'runtime')
    settings, settings_sha = _file(root / SETTINGS, RESULT_LIMIT, contents=True)
    local = _json(settings)
    _require(type(local) is dict and local.get('pynifly') == '' and local.get('addonDirectory') == '',
             'Use prepared Morphbench settings with bundled PyNifly and the default plugin directory')
    version, commit = app.get('version'), app.get('sourceCommit')
    _require(type(version) is str and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-[a-zA-Z0-9.]+)?', version)
             and type(commit) is str and re.fullmatch(r'[0-9a-f]{40}', commit)
             and runtime.get('platform') == 'win-amd64', 'Expected a structured Windows x64 Morphbench package')
    pin = {'schemaVersion': VERSION, 'version': version, 'sourceCommit': commit,
           'applicationManifestSha256': app_sha, 'runtimeManifestSha256': runtime_sha, 'settingsSha256': settings_sha}
    _require(approved is None or pin == approved, 'Morphbench manifests or settings differ from approved pins')

    inventory = {}
    for files, prefix, bases in ((app['files'], '', {'app', 'launcher'}),
                                 (runtime['files'], 'launcher/', {'launcher'})):
        for name, sha in files.items():
            relative = _relative(prefix + name)
            key = relative.as_posix()
            _require(relative.parts[0] in bases and _sha(sha) and inventory.setdefault(key, sha) == sha,
                     'Morphbench package paths or digests conflict')
    required = {'app/mb.py', 'launcher/mb.py', 'launcher/python/python.exe',
                'launcher/vendor/io_scene_nifly/NiflyDLL.dll'}
    _require(required <= inventory.keys() and len({name.casefold() for name in inventory}) == len(inventory),
             'Morphbench package lacks an unambiguous application and embedded runtime')
    expected_paths = inventory.keys() | set(PIN_FILES.values()) | {'.morphbench-install.lock'}
    count = 0
    for folder, directories, files in os.walk(root, onerror=_raise_walk_error):
        for name in directories:
            _entry(Path(folder) / name, directory=True)
        for name in files:
            path = Path(folder) / name
            info = _entry(path)
            count += 1
            _require(count <= len(expected_paths) and path.relative_to(root).as_posix() in expected_paths,
                     'Clean Morphbench copy contains a file outside the approved inventories')
            if name == '.morphbench-install.lock':
                _require(info.st_size == 0, 'Unexpected Morphbench installation lock content')
    limit = 2 * 1024**3
    for name, sha in inventory.items():
        path = root / name
        _file(path, min(limit, 512 * 1024**2), expected=sha)
        limit -= path.stat().st_size
        _require(limit >= 0, 'Morphbench package inventory exceeds its bound')
    return pin


def _pin(value):
    _require(type(value) is dict and set(value) == {'schemaVersion', 'version', 'sourceCommit', *PIN_FILES}
             and type(value['schemaVersion']) is int and value['schemaVersion'] == VERSION
             and all(_sha(value[key]) for key in PIN_FILES), 'Invalid operator-approved Morphbench pins')
    return value


def _request(value):
    common = {'schemaVersion', 'extension', 'operation'}
    _require(type(value) is dict and common <= value.keys() and type(value['schemaVersion']) is int
             and value['schemaVersion'] == VERSION and value['extension'] == EXTENSION and type(value['operation']) is str,
             'Unsupported Morphbench offline request')
    operation = value['operation']
    if operation == 'runtime-physics':
        _require(value.keys() == common, 'Runtime physics request carries unsupported fields')
        return operation, {}, []
    options = {'summary': set(), 'morphs': set(), 'strain': {'morph', 'amount', 'threshold'}}
    if operation == 'morphs' and 'morph' in value:
        options['morphs'].add('morph')
    _require(operation in options and value.keys() == common | {'inputs'} | options[operation],
             'Unsupported Morphbench operation or fields')
    inputs = value['inputs']
    _require(type(inputs) is dict and set(inputs) == {'nif', 'tri'}, 'Supply explicit NIF and TRI pins')
    for suffix, item in inputs.items():
        _require(type(item) is dict and set(item) == {'path', 'sha256'} and _sha(item['sha256'])
                 and _relative(item['path']).suffix.casefold() == '.' + suffix, 'Invalid pinned mesh or TRI input')
    if 'morph' not in value:
        return operation, inputs, []
    morph = value['morph']
    _require(type(morph) is str and 0 < len(morph) <= 128 and morph.isprintable(), 'Invalid morph selector')
    arguments = ['--morph=' + morph]
    if operation == 'strain':
        for key, minimum, maximum in (('amount', -16, 16), ('threshold', 0, 10)):
            number = value[key]
            _require(type(number) in (int, float) and minimum <= number <= maximum, 'Invalid geometric strain ' + key)
            arguments.append('--' + key + '=' + str(number))
    return operation, inputs, arguments


def _invoke(root, scratch, operation, inputs, arguments, timeout):
    command = [str(root / 'launcher/python/python.exe'), '-I', '-B', str(root / 'launcher/mb.py'), '--json',
               operation, str(inputs['nif']), '--tri', str(inputs['tri']), *arguments]
    system = os.environ.get('SystemRoot', '')
    _require(os.name == 'nt' and Path(system).is_absolute(), 'Morphbench companion requires Windows x64')
    clean = {'SYSTEMROOT': system, 'WINDIR': system, 'PATH': str(Path(system) / 'System32'),
             'MORPHBENCH_APP': str(root / 'app'), 'MORPHBENCH_RUNTIME_HOME': str(root / 'launcher'),
             'MORPHBENCH_LANG': 'en', **{key: str(scratch) for key in ('TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA')}}
    stdout, stderr = scratch / 'stdout', scratch / 'stderr'
    with stdout.open('wb') as out, stderr.open('wb') as err:
        result = subprocess.run(command, shell=False, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                cwd=scratch, env=clean, timeout=timeout, check=False)
    return result.returncode, _file(stdout, RESULT_LIMIT, contents=True)[0], _file(stderr, RESULT_LIMIT, contents=True)[0]


def execute(request_file, output, *, root=None, approval=None, input_root=None, timeout=45):
    raw, request_sha = _file(request_file, 64 * 1024, contents=True)
    operation, inputs, arguments = _request(_json(raw))
    _entry(output.parent, directory=True)
    if root is not None:
        _require(not output.is_relative_to(root), 'Use a result directory outside the Morphbench installation')
    if input_root is not None:
        _require(not output.is_relative_to(input_root), 'Use a result directory outside the original input tree')
    if operation != 'runtime-physics':
        _require(all(path is not None for path in (root, approval, input_root)),
                 'Mesh analysis needs the approved Morphbench installation and input root')
        _require(type(timeout) in (int, float) and 1 <= timeout <= 120, 'Specify a timeout within 1–120 seconds')
        tool = inspect_tool(root, _pin(_json(_file(approval, 64 * 1024, contents=True)[0])))
        _entry(input_root, directory=True)
    output.mkdir()
    (output / 'request.json').write_bytes(raw)
    result = {'schemaVersion': VERSION, 'extension': EXTENSION, 'operation': operation, 'requestSha256': request_sha,
              'scope': 'offline-file-geometry'}
    if operation == 'runtime-physics':
        result.update(scope='runtime-physics', status='unavailable', reasonCode='runtime-physics-needs-game-evidence')
    else:
        result.update(tool=tool, inputs=inputs)
        try:
            with tempfile.TemporaryDirectory(dir=output, prefix='work-') as name:
                scratch = Path(name)
                staged = {}
                for suffix, pin in inputs.items():
                    staged[suffix] = scratch / ('input.' + suffix)
                    with staged[suffix].open('xb') as destination:
                        _file(input_root / _relative(pin['path']), MESH_LIMIT, expected=pin['sha256'], copy_to=destination)
                code, stdout, stderr = _invoke(root, scratch, operation, staged, arguments, timeout)
                for suffix, pin in inputs.items():
                    _file(staged[suffix], MESH_LIMIT, expected=pin['sha256'])
            inspect_tool(root, tool)
            result.update(exitCode=code, toolIntegrity='inventory-sha256-before-and-after', evidence={})
            for filename, data in (('morphbench.stdout', stdout), ('morphbench.stderr', stderr)):
                (output / filename).write_bytes(data)
                result['evidence'][filename] = {'bytes': len(data), 'sha256': _digest(data)}
            if code != 0:
                result.update(status='unavailable', reasonCode='morphbench-refused-or-failed')
            else:
                observed = _json(stdout)
                _require(type(observed) is (dict if operation == 'summary' else list), 'Unexpected Morphbench JSON shape')
                result.update(status='observed', observation=observed)
        except subprocess.TimeoutExpired:
            result.update(status='unavailable', reasonCode='morphbench-timeout')
        except (OSError, ValueError, RecursionError):
            result.update(status='unavailable', reasonCode='input-tool-or-response-verification-failed')
    (output / 'receipt.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    pin = commands.add_parser('pin', help='Show candidate pins from the separately acquired installation')
    pin.add_argument('--tool-root', type=Path, required=True)
    observe = commands.add_parser('observe', help='Collect one optional offline Morphbench observation')
    for key in ('request', 'output', 'tool-root', 'tool-pin', 'input-root'):
        observe.add_argument('--' + key, type=Path, required=key in ('request', 'output'))
    observe.add_argument('--timeout', type=float, default=45)
    args = parser.parse_args(argv)
    def absolute(path):
        return Path(os.path.abspath(path)) if path is not None else None

    try:
        if args.command == 'pin':
            print(json.dumps(inspect_tool(absolute(args.tool_root)), indent=2))
            return 0
        result = execute(absolute(args.request), absolute(args.output), root=absolute(args.tool_root),
                         approval=absolute(args.tool_pin), input_root=absolute(args.input_root), timeout=args.timeout)
    except (OSError, ValueError, RecursionError) as error:
        parser.exit(2, f'{parser.prog}: {error}\n')
    print(json.dumps({key: result[key] for key in ('operation', 'status')}, indent=2))
    return 0 if result['status'] == 'observed' else 2


if __name__ == '__main__':
    raise SystemExit(main())
