"""Read Skyrim plugin metadata, record identities and selected content without loading a plugin."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from mmap import ACCESS_READ, mmap
from pathlib import Path
import os
import stat
from struct import Struct, unpack_from
import zlib

from . import vmad


@contextmanager
def mapped(file):
    """Only read the exact file selected by the saved-profile projection."""
    path = Path(file['path'])
    with path.open('rb') as stream:
        before = os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or not before.st_size
                or (before.st_size, before.st_mtime_ns) != (file['size'], file['modifiedNs'])):
            raise ValueError('empty, unavailable or changed input')
        with mmap(stream.fileno(), 0, access=ACCESS_READ) as blob:
            yield blob
        after = path.stat()
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns):
            raise ValueError('input changed during analysis')


def text(raw):
    value = raw.rstrip(b'\0')
    if b'\0' in value:
        raise ValueError('embedded null in name')
    return value.decode('utf-8')


def pex_layout(blob, script):
    """Check declarations with the live parser. A nonstandard size is offline evidence only."""
    from skyrim_autotest.pex import declarations

    raw = blob[:]
    try:
        declarations(raw, script)
        return 'standard'
    except ValueError as failure:
        if str(failure) != 'wrong PEX object size':
            raise
    # The strict reader has already qualified the header and the single class.
    # Find its size word without guessing a byte pattern in the string table.
    pos = 16

    def count():
        nonlocal pos
        result = unpack_from('>H', raw, pos)[0]
        pos += 2
        return result

    def skip_strings(n):
        nonlocal pos
        for _ in range(n):
            length = count()
            pos += length

    skip_strings(3)
    skip_strings(count())
    debug = raw[pos]
    pos += 1
    if debug:
        pos += 8
        for _ in range(count()):
            pos += 7
            lines = count()
            pos += 2 * lines
    flags = count()
    pos += 3 * flags + 4  # object count, then class symbol
    remaining = len(raw) - pos - 4
    if unpack_from('<I', raw, pos)[0] != remaining:
        raise ValueError('wrong PEX object size')
    # Re-run full validation over a temporary byte string. Neither the PEX on
    # disk nor the live parser is changed. Never publish these as declarations.
    declarations(raw[:pos] + (remaining + 4).to_bytes(4, 'big') + raw[pos + 4:], script)
    return 'little_endian_payload_only'


def fields(data):
    """Subrecords can carry an extended byte count in a preceding XXXX."""
    at, extended = 0, None
    while at < len(data):
        if at + 6 > len(data):
            raise ValueError('truncated subrecord')
        tag, size = unpack_from('<4sH', data, at)
        at += 6
        if tag == b'XXXX':
            if size != 4 or at + 4 > len(data) or extended is not None:
                raise ValueError('invalid XXXX size')
            extended, = unpack_from('<I', data, at)
            at += 4
            continue
        if extended is not None:
            size, extended = extended, None
        if at + size > len(data):
            raise ValueError('subrecord outside record')
        yield tag, data[at:at + size]
        at += size
    if extended is not None:
        raise ValueError('dangling XXXX size')


def scripts(data):
    items, _ = vmad.parse(data, b'', lambda x: x)
    return frozenset(item.name for item in items if item.scope == 'direct')


_HEADER = Struct('<4sIII')
_CONTENT = {b'ARMO', b'ARMA', b'ACTI', b'QUST', b'MGEF', b'BOOK', b'WEAP', b'MISC', b'CONT',
            b'FURN', b'SPEL', b'AMMO', b'ALCH', b'INGR', b'FLOR', b'RACE', b'NPC_', b'KEYM',
            b'DOOR', b'PERK', b'ENCH', b'LIGH', b'SLGM', b'HAZD', b'PROJ', b'SCRL', b'TACT',
            b'PACK', b'SCEN', b'DIAL', b'INFO', b'REFR', b'ACHR', b'CELL', b'WRLD', b'ANIO', b'STAT', b'MSTT'}
_SPARSE = {b'REFR', b'ACHR', b'CELL', b'WRLD', b'DIAL', b'INFO'}
_MAX_RECORD = 64 * 1024 * 1024


def records(blob, start, stop, *, all_ids, depth=0):
    if depth > 24:
        raise ValueError('nested groups exceed limit')
    while start < stop:
        if stop - start < 24:
            raise ValueError('truncated record header')
        tag, size, flags, form = _HEADER.unpack_from(blob, start)
        data = start + 24
        end = start + size if tag == b'GRUP' else data + size
        if end < data or end > stop:
            raise ValueError('record exceeds group')
        if tag == b'GRUP':
            if all_ids or depth or blob[start + 8:start + 12] in _CONTENT:
                yield from records(blob, data, end, all_ids=all_ids, depth=depth + 1)
        else:
            yield tag, flags, form, data, end
        start = end


def payload(blob, at, end, flags):
    if end - at > _MAX_RECORD:
        raise ValueError('oversized record')
    if not flags & 0x40000:
        return blob[at:end]
    if end - at < 4:
        raise ValueError('missing uncompressed length')
    size, = unpack_from('<I', blob, at)
    if size > _MAX_RECORD:
        raise ValueError('oversized compressed record')
    inflate = zlib.decompressobj()
    try:
        raw = inflate.decompress(blob[at + 4:end], size + 1)
    except zlib.error as exc:
        raise ValueError('broken compressed record') from exc
    if len(raw) != size or not inflate.eof or inflate.unused_data:
        raise ValueError('compressed record length mismatch')
    return raw


@dataclass(slots=True)
class Entry:
    kind: str
    deleted: bool
    attachments: frozenset | None = frozenset()
    links: tuple = ()
    bindings: tuple = ()
    npc: tuple = ()
    editor: str = ''
    models: tuple = ()


@dataclass(slots=True)
class Plugin:
    name: str
    version: float
    masters: tuple
    light: bool
    bad_ids: list = field(default_factory=list)
    entries: dict = field(default_factory=dict)
    gaps: dict = field(default_factory=dict)
    own: dict = field(default_factory=dict)
    overrides: dict = field(default_factory=dict)
    partial: dict = field(default_factory=dict)


def parse(blob, name, *, content=True):
    if len(blob) < 24 or blob[:4] != b'TES4':
        raise ValueError('missing TES4 header')
    _, flags, _, at, end = next(records(blob, 0, len(blob), all_ids=True))
    masters, version = [], None
    for tag, value in fields(payload(blob, at, end, flags)):
        if tag == b'MAST':
            master = text(value)
            if not master or master.casefold() in masters or any(s in master for s in '/\\:'):
                raise ValueError('missing, invalid or repeated MAST name')
            masters.append(master.casefold())
        if tag == b'HEDR':
            if len(value) != 12 or version is not None:
                raise ValueError('invalid HEDR')
            version = round(unpack_from('<f', value)[0], 4)
    if version is None or not 0 < version < 100 or len(masters) > 254:
        raise ValueError('invalid plugin header')
    plugin = Plugin(name, version, tuple(masters), bool(flags & 0x200) or name.casefold().endswith('.esl'))
    if not content and not plugin.light:
        return plugin
    names = (*masters, name.casefold())

    def key(fid):
        if fid >> 24 >= len(names):
            raise ValueError('unresolved file-local master index')
        return names[fid >> 24], fid & 0xFFFFFF

    tags = {}
    for tag, flags, fid, at, end in records(blob, end, len(blob), all_ids=True):
        if plugin.light and fid >> 24 == len(masters) and fid & 0xFFFFFF > 0xFFF:
            plugin.bad_ids.append(fid)
        if not content or not fid:
            continue
        index, local = fid >> 24, fid & 0xffffff
        kind = None if flags & 0x20 else tags.setdefault(tag, tag)
        if index == len(masters):
            plugin.own[local] = kind
        elif index < len(masters):
            plugin.overrides[(names[index], local)] = kind
        if tag not in _CONTENT:
            continue
        try:
            raw = b'' if flags & 0x20 else payload(blob, at, end, flags)
            # Sparse winning overrides without VMAD are significant when removing
            # an earlier binding. New references with no VMAD only need a form ID.
            if tag in _SPARSE and b'VMAD' not in raw and index == len(masters):
                continue
            identity = key(fid)
            if identity in plugin.entries:
                raise ValueError('duplicate record identity')
            entry = Entry(tag.decode('ascii'), bool(flags & 0x20))
            if not entry.deleted:
                links, models = [], []
                npc = {}
                for field_name, value in fields(raw):
                    if field_name == b'VMAD':
                        entry.bindings, limit = vmad.parse(value, tag, key)
                        entry.attachments = frozenset(x.name for x in entry.bindings if x.scope == 'direct')
                        if limit:
                            plugin.partial.setdefault((entry.kind, limit), []).append(fid)
                    elif field_name == b'EDID' and tag in (b'NPC_', b'ARMA', b'ARMO', b'QUST'):
                        entry.editor = value.rstrip(b'\0').decode('utf8', 'replace')
                    elif ((tag == b'ARMO' and field_name in (b'MOD2', b'MOD4')) or
                          (tag in (b'ANIO', b'STAT', b'MSTT', b'WEAP', b'MISC', b'FURN', b'DOOR', b'ACTI',
                                   b'CONT', b'ALCH', b'INGR', b'AMMO', b'KEYM') and field_name == b'MODL')):
                        path = text(value).strip().replace('\\', '/').casefold().lstrip('/')
                        if path.endswith('.nif'):
                            models.append((field_name.decode(), 'meshes/' + path.removeprefix('meshes/')))
                    elif tag == b'NPC_' and field_name in (b'RNAM', b'VTCK', b'TPLT') and len(value) == 4:
                        ref, = unpack_from('<I', value)
                        npc[field_name] = key(ref) if ref else None
                    elif tag == b'NPC_' and field_name == b'ACBS' and len(value) >= 20:
                        npc[b'traits'] = bool(unpack_from('<H', value, 18)[0] & 1)
                    elif tag == b'ARMO' and field_name == b'MODL' and len(value) == 4:
                        ref, = unpack_from('<I', value)
                        if ref:
                            links.append(key(ref))
                    elif tag == b'ARMA' and field_name in (b'MOD2', b'MOD3', b'MOD4', b'MOD5'):
                        path = text(value).strip().replace('\\', '/').casefold().lstrip('/')
                        if path:
                            links.append('meshes/' + path.removeprefix('meshes/'))
                            models.append((field_name.decode(), links[-1]))
                entry.links = tuple(links)
                entry.models = tuple(models)
                if tag == b'NPC_':
                    entry.npc = tuple(npc.get(field) for field in (b'RNAM', b'VTCK', b'TPLT', b'traits'))
            plugin.entries[identity] = entry
        except ValueError as exc:
            # Never infer a lost script or link from a record we failed to decode.
            plugin.gaps.setdefault(str(exc), []).append(fid)
            if fid >> 24 < len(names):
                plugin.entries[key(fid)] = Entry(tag.decode('ascii'), False, None)
    return plugin
