"""Static provider and Papyrus contracts. No DLL or script is executed."""
from collections import Counter, defaultdict
from struct import unpack_from


def _version(raw):
    key = bytes.fromhex('bd04effe00000100')
    offset = raw.find(key)
    if offset < 0 or offset + 52 > len(raw) or raw.find(key, offset + 1) >= 0:
        return None
    minor, major, revision, patch = unpack_from('<4H', raw, offset + 8)
    return f'{major}.{minor}.{patch}.{revision}'


def _metadata(raw):
    return _version(raw), raw.find(b'GetActivePlugins\0') >= 0


def _versions(assets, scripts, layers, read, emit, vr):
    result = {}
    for filename in ('po3_papyrusextender.dll', 'skee64.dll', 'skeevr.dll'):
        path = 'skse/plugins/' + filename
        rows = []
        for source in assets.files.get(path, ()):
            info = read('library_metadata', source, _metadata)
            if info:
                rows.append(dict(source=source['name'], fixedFileVersion=info[0], **(
                    dict(literalGetActivePlugins=info[1]) if filename.startswith('po3_') else {})))
        if rows:
            result[filename] = rows
    if vr and 'skee64.dll' in result:
        emit('review', 'parallel_edition_library', 'skee64.dll', se=result['skee64.dll'],
             vr=result.get('skeevr.dll', []))
    ext = result.get('po3_papyrusextender.dll')
    if ext:
        name = 'po3_sksefunctions'
        cls = scripts.load(name)
        path = 'scripts/' + name + '.pex'
        src = assets.files.get(path)
        source = src[0]['name'] if src else None
        version = layers.get(source, {}).get('version')
        function = 'getactiveplugins' in cls.functions if cls else None
        if (ext[0]['literalGetActivePlugins'] and function is False or
                version and ext[0]['fixedFileVersion'] and version.split('.')[:3] != ext[0]['fixedFileVersion'].split('.')[:3]):
            emit('risk', 'native_script_version', path, scriptSource=source,
                 providerPackageVersion=version, native=ext, declaredGetActivePlugins=function)
        result[path] = dict(source=source, providerPackageVersion=version, declaredGetActivePlugins=function)
    return result


def inspect(assets, origins, scripts, layers, read, emit, *, vr=False):
    """Check static class references even in scripts not directly attached to a winning form."""
    counters, classes = Counter(), defaultdict(list)
    versions = _versions(assets, scripts, layers, read, emit, vr)
    providers = defaultdict(list)
    for key, entries in assets.files.items():
        if key.startswith('skse/plugins/') and key.endswith('.dll') and key.count('/') == 2:
            providers[entries[0]['name']].append(key)
    for path in sorted(assets.files.keys() | assets.locations.keys()):
        if not path.startswith('scripts/') or not path.endswith('.pex') or path.count('/') != 1:
            continue
        if path in assets.files:
            rows = assets.files[path]
            source = rows[0]['name']
            for lower in rows[1:]:
                if source in providers and source != lower['name']:
                    classes['native_script_overlay', source, lower['name']].append((path, ''))
        else:
            archive = assets.locations[path][-1][0]
            if origins[archive] != 'plugin_stem':
                continue
            source = assets.files[archive][0]['name']
        info = scripts.load(path[8:-4])
        if not info:
            counters['unparsed'] += 1
            continue
        counters['checked'] += 1
        if info.parent and f'scripts/{info.parent}.pex' not in assets:
            classes['pex_parent_unresolved', source, info.parent].append((path, 'extends'))
        for target, method in info.calls:
            counters['staticCallTargets'] += 1
            if f'scripts/{target}.pex' not in assets:
                classes['pex_call_unresolved', source, target].append((path, method))
            elif target != info.name:
                other = scripts.load(target)
                if other and method not in other.functions:
                    _, methods, limit = scripts.hierarchy(target)
                    if not limit and method not in methods:
                        classes['pex_method_unresolved', source, target].append((path, method))
    for (rule, source, target), pairs in sorted(classes.items()):
        emit('review', rule, source, target=target, dlls=sorted(providers.get(source, ())), count=len(pairs),
             paths=sorted({p for p, _ in pairs}), examples=[dict(file=p, method=m) for p, m in sorted(pairs)[:8]])
    return dict(counters, versions=versions)
