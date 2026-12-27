"""Inspect Skyrim NIF block tables and explicit texture slots. No render-time claims."""
from collections import Counter, defaultdict
from struct import unpack_from

from .assets import normalized


def texture_sets(data):
    """TES5 classic/SSE blocks with an explicit BSShaderTextureSet count and lengths."""
    pos = 0

    def get(count):
        nonlocal pos
        start = pos
        pos += count
        if pos > len(data):
            raise ValueError('truncated NIF header or block')
        return data[start:pos]

    def number(size=4):
        return int.from_bytes(get(size), 'little')

    def string():
        size = number()
        if size > 1 << 20:
            raise ValueError('oversized NIF string')
        return get(size)

    header = b'Gamebryo File Format, Version 20.2.0.7\n'
    if get(len(header)) != header or number() != 0x14020007 or number(1) != 1 or number() != 12:
        raise ValueError('unsupported NIF header')
    count, version = number(), number()
    if count > 200_000 or version not in (83, 100):
        raise ValueError('unsupported NIF stream')
    for _ in range(3):
        get(number(1))
    types = [string() for _ in range(number(2))]
    indices = get(count * 2)
    sizes = get(count * 4)
    num = number()
    number()
    if num > 500_000:
        raise ValueError('oversized NIF string table')
    for _ in range(num):
        string()
    get(number() * 4)
    result = []
    for i in range(count):
        kind, = unpack_from('<H', indices, i * 2)
        size, = unpack_from('<I', sizes, i * 4)
        if kind >= len(types) or pos + size > len(data):
            raise ValueError('invalid NIF block range')
        if types[kind] != b'BSShaderTextureSet':
            pos += size
            continue
        end = pos + size
        length = number()
        if length > 64:
            raise ValueError('unexpected texture count')
        for slot in range(length):
            raw = string().rstrip(b'\0')
            if not raw.lower().endswith(b'.dds'):
                continue
            try:
                name = raw.decode('utf-8')
            except UnicodeError:
                name = raw.decode('cp1252', 'replace')
            key = normalized(name.strip())
            if '\0' in key:
                raise ValueError('invalid NIF texture name')
            result.append((i, slot, 'textures/' + key.removeprefix('textures/')))
        if pos != end:
            raise ValueError('inconsistent texture set size')
    return tuple(result)


def inspect(assets, origins, emit, model_refs):
    """Prefer loose winners. Include mod archives, excluding baseline game-only meshes."""
    summary = Counter()
    counts = defaultdict(Counter)
    absent = defaultdict(lambda: defaultdict(list))
    for name in sorted(assets.files.keys() | assets.locations.keys()):
        if not name.startswith('meshes/') or not name.endswith('.nif'):
            continue
        if name in assets.files:
            provider = assets.files[name][0]
            source = provider['name']
            archive = None
        else:
            archive = assets.locations[name][-1][0]
            if origins[archive] != 'plugin_stem':
                summary['baseArchiveOnly'] += 1
                continue
            source = assets.files[archive][0]['name']
        counts[source, archive]['candidates'] += 1
        if name in model_refs:
            counts[source, archive]['linked'] += 1
        slots = assets.extract(name, 'textureSets', texture_sets, limit=64 << 20)
        if slots is None:
            summary['unparsed'] += 1
            continue
        summary['parsed'] += 1
        summary['slots'] += len(slots)
        for block, slot, texture in slots:
            if texture not in assets:
                absent[source, archive][texture].append(dict(mesh=name, block=block, slot=slot,
                                                            record=model_refs.get(name)))
    for (provider, archive), paths in absent.items():
        for refs in paths.values():
            refs.sort(key=lambda ref: ref['record'] is None)
        linked = sorted(p for p, refs in paths.items() if refs[0]['record'])
        emit('review', 'missing_texture', provider, archive=archive, count=len(paths),
             providerMeshes=dict(counts[provider, archive]), referencedPaths=linked,
             inventoryOnly=sorted(paths.keys() - set(linked)),
             folders=dict(Counter(p.rsplit('/', 1)[0] for p in paths)),
             references=sum(map(len, paths.values())), paths=sorted(paths),
             examples=[dict(texture=key, **refs[0]) for key, refs in sorted(paths.items())[:12]],
             origins={key: refs[0] for key, refs in sorted(paths.items())})
    return dict(summary)
