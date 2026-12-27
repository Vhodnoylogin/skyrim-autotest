"""Inspect Skyrim NIF block tables and explicit texture slots. No render-time claims."""
from collections import Counter, defaultdict
from struct import unpack_from

from .assets import normalized


def texture_sets(data):
    """TES5 classic/SSE blocks with an explicit BSShaderTextureSet count and lengths."""
    pos, limit = 0, len(data)

    def get(count):
        nonlocal pos
        start = pos
        pos += count
        if pos > limit:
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
    result, issues = [], []
    for i in range(count):
        kind, = unpack_from('<H', indices, i * 2)
        size, = unpack_from('<I', sizes, i * 4)
        if kind >= len(types) or pos + size > len(data):
            reason = f'invalid NIF block range at block {i}, offset {pos}, size {size}'
            first = next((item for item in issues if item['slot'] is None), None)
            if first:
                reason += (f". First suspect texture block {first['block']}, "
                           f"size {first['size']}, {first['reason']}")
            raise ValueError(reason)
        if types[kind] != b'BSShaderTextureSet':
            pos += size
            continue
        limit = pos + size
        try:
            length = number()
            if length > 64:
                raise ValueError('unexpected texture count ' + str(length))
            # Validate the entire layout before trusting any slot in this block.
            entries = [string().rstrip(b'\0') for _ in range(length)]
            if pos != limit:
                raise ValueError('inconsistent texture set size')
        except ValueError as exc:
            issues.append(dict(block=i, size=size, slot=None, reason=str(exc)))
            continue
        finally:
            pos, limit = limit, len(data)
        for slot, raw in enumerate(entries):
            if not raw.lower().endswith(b'.dds'):
                continue
            try:
                name = raw.decode('utf-8')
            except UnicodeError:
                name = raw.decode('cp1252', 'replace')
            try:
                name = name.strip()
                if name.startswith(('/', '\\')) or '\0' in name:
                    raise ValueError('invalid NIF texture name')
                key = normalized(name)
            except ValueError as exc:
                issues.append(dict(block=i, slot=slot, reason=str(exc), value=name[:512]))
                continue
            result.append((i, slot, 'textures/' + key.removeprefix('textures/')))
    return tuple(result), tuple(issues)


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
        decoded = assets.extract(name, 'textureSets', texture_sets, limit=64 << 20)
        if decoded is None:
            summary['unparsed'] += 1
            continue
        slots, issues = decoded
        summary['partial' if issues else 'parsed'] += 1
        for issue in issues:
            rule = 'invalid_texture_block' if issue['slot'] is None else 'invalid_texture_slot'
            summary[rule] += 1
            emit('review', rule, source, mesh=name, archive=archive, record=model_refs.get(name), **issue)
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
