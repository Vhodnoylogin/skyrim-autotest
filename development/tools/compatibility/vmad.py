"""Read typed TES5 VMAD data. Keep direct attachments separate from aliases and fragments."""
from dataclasses import dataclass
from sys import intern


@dataclass(frozen=True, slots=True)
class Property:
    name: str
    kind: int
    values: tuple


@dataclass(frozen=True, slots=True)
class Binding:
    scope: str
    name: str
    properties: tuple = ()
    function: str = ''


class Reader:
    def __init__(self, data, resolve):
        self.data = data
        self.pos = 0
        self.resolve = resolve

    def take(self, length):
        end = self.pos + length
        if length < 0 or end > len(self.data):
            raise ValueError('truncated VMAD')
        raw = self.data[self.pos:end]
        self.pos = end
        return raw

    def number(self, n=2):
        return int.from_bytes(self.take(n), 'little')

    def name(self):
        raw = self.take(self.number())
        if b'\0' in raw:
            raise ValueError('embedded null in VMAD name')
        return intern(raw.decode('utf8').casefold())

    def obj(self, fmt):
        raw = self.take(8)
        start = 4 if fmt == 2 else 0
        alias = int.from_bytes(raw[2:4] if fmt == 2 else raw[4:6], 'little', signed=True)
        fid = int.from_bytes(raw[start:start + 4], 'little')
        if not fid or fid == 0xffffffff:
            return None, alias
        try:
            return self.resolve(fid), alias
        except ValueError:
            return ('', fid), alias

    def prop(self, fmt):
        name = self.name()
        kind = self.number(1)
        self.take(1)  # status
        if kind == 0:
            return Property(name, kind, ())
        if kind not in (1, 2, 3, 4, 5, 11, 12, 13, 14, 15):
            raise ValueError('unsupported VMAD property type')
        count = self.number(4) if kind > 10 else 1
        base = kind % 10
        if count > min(1_000_000, (len(self.data) - self.pos) // (0, 8, 2, 4, 4, 1)[base]):
            raise ValueError('invalid VMAD property count')
        if base == 1:
            values = tuple(self.obj(fmt) for _ in range(count))
        elif base == 2:
            # Preserve arbitrary localized bytes for equality without decoding text.
            values = tuple(self.take(self.number()) for _ in range(count))
        else:
            values = (self.take(count * (1 if base == 5 else 4)),)
        return Property(name, kind, values)

    def scripts(self, scope):
        version, fmt, count = self.number(), self.number(), self.number()
        if version not in (4, 5) or fmt not in (1, 2):
            raise ValueError('unsupported VMAD version or object format')
        entries = []
        for _ in range(count):
            name = self.name()
            self.take(1)
            properties = tuple(self.prop(fmt) for _ in range(self.number()))
            if name:
                entries.append(Binding(scope, name, properties))
        return fmt, entries

    def fragments(self, tag, fmt):
        def fragment(prefix):
            self.take(prefix)
            script, name = self.name(), self.name()
            if script:
                out.append(Binding('fragment', script, function=name))

        out = []
        self.take(1)  # extra bind data version
        if tag == b'QUST':
            count = self.number()
            self.name()
            for _ in range(count):
                fragment(9)
            for _ in range(self.number()):
                _, alias = self.obj(fmt)
                _, entries = self.scripts(f'alias:{alias}')
                out.extend(entries)
        elif tag in (b'INFO', b'PACK', b'SCEN'):
            flags = self.number(1)
            if flags & ~(7 if tag == b'PACK' else 3):
                raise ValueError('unknown VMAD fragment flags')
            self.name()
            for _ in range(flags.bit_count()):
                fragment(1)
            if tag == b'SCEN':
                for _ in range(self.number()):
                    fragment(6)
        elif tag == b'PERK':
            self.name()
            for _ in range(self.number()):
                fragment(5)
        if self.pos != len(self.data):
            raise ValueError('unparsed VMAD extension')
        return out


def parse(data, tag, resolve):
    reader = Reader(data, resolve)
    fmt, direct = reader.scripts('direct')
    if reader.pos == len(data):
        return tuple(direct), None
    try:
        extra = reader.fragments(tag, fmt)
    except ValueError as exc:
        return tuple(direct), str(exc)
    return tuple(direct + extra), None
