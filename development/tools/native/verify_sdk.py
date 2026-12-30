"""Compare external native inputs with the SDK inventory for the distributed builds."""
import argparse
import hashlib
import json
from pathlib import Path

LOCK = Path(__file__).with_name('sdk-lock.json')
HEADERS = {'.h', '.hh', '.hpp', '.hxx', '.inc', '.inl', '.ipp', '.def', '.tpp', '.ixx'}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tree(folder):
    root = Path(folder).resolve(strict=True)
    return inventory(root, (p for p in root.rglob('*') if p.suffix.lower() in HEADERS and p.is_file()))


def inventory(root, files):
    """Hash exact bytes under portable, sorted relative names, independently of drive and mtime."""
    entries = sorted((p.relative_to(root).as_posix(), p) for p in files)
    if not entries:
        raise ValueError('Empty SDK input: ' + str(root))
    checksum = hashlib.sha256()
    names = set()
    for name, path in entries:
        if name.casefold() in names or not path.resolve(strict=True).is_relative_to(root):
            raise ValueError('Ambiguous SDK input: ' + name)
        names.add(name.casefold())
        checksum.update(name.encode('utf-8') + b'\0' + bytes.fromhex(digest(path)))
    return dict(count=len(entries), sha256=checksum.hexdigest())


def libraries(paths):
    result = {}
    for path in map(Path, paths):
        name = path.name.lower()
        if name in result or path.suffix.lower() != '.lib':
            raise ValueError('Unexpected or duplicate native library: ' + name)
        result[name] = digest(path)
    return result


def includes(base, names, paths):
    return {label: tree(p) for label, p in zip(('CommonLib', 'OpenVR', *names),
            (base / 'include', base / 'extern/openvr/headers', *paths), strict=True)}


def physics(settings):
    base = Path(settings['devbench']) / 'lib/commonlibsse-ng'
    names = ('json', 'DirectXMath', 'DirectXTK', 'spdlog', 'rapidcsv', 'SimpleIni', 'Xbyak',
             'Bullet', 'FSMP bridge', 'FSMP API')
    return dict(headers=includes(base, names, settings['includes']),
                libraries=libraries(settings['libraries']), defines=settings.get('defines', []))


def world_se(settings):
    base = Path(settings['source']['path'])
    names = ('rapidcsv', 'spdlog', 'DirectXTK', 'DirectXMath', 'Xbyak', 'SimpleIni', 'json')
    return dict(headers=includes(base, names, settings['includeDirs']),
                libraries=libraries(item['path'] for item in (settings['library'], *settings['linkLibraries'])))


def wait_se(commonlib, prefix):
    sources = json.loads(LOCK.read_bytes())['waitSources']
    root = commonlib.resolve(strict=True) / 'src'
    return dict(sources=inventory(root, (root / (path + '.cpp') for path in sources)),
                headers=dict(CommonLib=tree(commonlib / 'include'), prefix=tree(prefix / 'include')),
                libraries=libraries(prefix / 'lib' / name for name in ('fmt.lib', 'spdlog.lib', 'DirectXTK.lib')))


def verify(name, observed):
    expected = json.loads(LOCK.read_bytes())[name]
    for field in expected.keys() | observed.keys():
        before, after = expected.get(field), observed.get(field)
        if before != after:
            changed = ''
            if isinstance(before, dict) and isinstance(after, dict):
                changed = ', '.join(sorted(key for key in before.keys() | after.keys()
                                           if before.get(key) != after.get(key)))
            raise ValueError(f'Unexpected {name} {field} {changed}'.rstrip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--physics-toolchain', type=Path, required=True)
    parser.add_argument('--se-manifest', type=Path, required=True)
    parser.add_argument('--wait-commonlib', type=Path, required=True)
    parser.add_argument('--wait-prefix', type=Path, required=True)
    args = parser.parse_args()
    for name, result in (
        ('physics', physics(json.loads(args.physics_toolchain.read_bytes()))),
        ('worldSE', world_se(json.loads(args.se_manifest.read_bytes()))),
        ('waitSE', wait_se(args.wait_commonlib, args.wait_prefix)),
    ):
        verify(name, result)
        print(name, sum(h['count'] for h in result['headers'].values()), 'header entries,',
              len(result['libraries']), 'libraries match')


if __name__ == '__main__':
    main()
