"""Skyrim PEX bytecode declarations shared with Bridge Research."""
import hashlib
from io import BytesIO


# Operand counts for Skyrim opcodes 0..35. The three calls have a variable tail.
OPERANDS = (0,) + (3,) * 9 + (2,) * 5 + (3,) * 5 + (1, 2, 2, 3, 2, 3, 1, 3, 3, 3, 2, 2, 3, 3, 4, 4)


def declarations(data, script):
    stream = BytesIO(data)

    def take(n):
        raw = stream.read(n)
        if len(raw) != n:
            raise ValueError('truncated PEX')
        return raw

    def number(size=2):
        return int.from_bytes(take(size), 'big')

    def symbol():
        return strings[number()].decode('ascii')

    def value():
        kind = number(1)
        return kind, number((0, 2, 2, 4, 4, 1)[kind])

    def function():
        result = symbol()
        take(6)  # documentation and user flags
        flags = number(1)
        params = [dict(name=symbol(), type=symbol()) for _ in range(number())]
        locals_count = number()
        take(4 * locals_count)
        count = number()
        if flags & ~3 or flags & 2 and (count or locals_count):
            raise ValueError('invalid PEX function declaration')
        for _ in range(count):
            op = number(1)
            for _ in range(OPERANDS[op]):
                value()
            if op in (23, 24, 25):
                kind, length = value()
                if kind != 3 or length > 255:
                    raise ValueError('invalid PEX call length')
                for _ in range(length):
                    value()
        return flags & 1, dict(params=params, native=bool(flags & 2), returnType=result)

    if take(8) != bytes.fromhex('fa57c0de03020001'):
        raise ValueError('expected a Skyrim 3.2 PEX')
    take(8)
    for _ in range(3):
        take(number())  # discard the source and build host strings
    strings = [take(number()) for _ in range(number())]
    debug = number(1)
    if debug == 1:
        take(8)
        for _ in range(number()):
            take(7)
            take(2 * number())
    elif debug:
        raise ValueError('invalid PEX debug header')
    take(3 * number())
    if number() != 1 or symbol().casefold() != script.casefold():
        raise ValueError('wrong PEX class or count')
    size = number(4)  # includes the size field
    if size != len(data) - stream.tell() + 4:
        raise ValueError('wrong PEX object size')
    parent = symbol()
    take(8)
    for _ in range(number()):
        take(8)
        value()
    props = []
    for _ in range(number()):
        props.append(symbol())
        take(8)
        flags = number(1)
        if flags not in (1, 2, 3, 5, 6, 7):
            raise ValueError('invalid PEX property')
        if flags & 4:
            symbol()
        else:
            for bit in (1, 2):
                if flags & bit:
                    function()
    members, globals_ = [], []
    for _ in range(number()):
        state = symbol()
        for _ in range(number()):
            name = symbol()
            is_global, row = function()
            if not state and name.casefold() not in ('getstate', 'gotostate'):
                (globals_ if is_global else members).append(dict(name=name, **row))
    if stream.read(1):
        raise ValueError('trailing PEX data')
    return dict(name=script, parent=parent or None, properties=props, memberFunctions=members,
                globalFunctions=globals_, metadataSource='devbench-files', pexSha256=hashlib.sha256(data).hexdigest())
