"""Inventory names in Skyrim BSAs. Do not extract, decompress or trust member paths."""
from pathlib import Path
import re
from struct import Struct

from .records import text

_HEADER = Struct('<4s8I')
_DIRECTORY = {104: Struct('<QII'), 105: Struct('<QIIQ')}
_FILE = Struct('<QII')


def resources(blob):
    if len(blob) < _HEADER.size:
        raise ValueError('truncated BSA header')
    magic, version, table, flags, folders, count, dirs, names, _ = _HEADER.unpack_from(blob)
    if magic != b'BSA\0' or version not in _DIRECTORY or flags & 3 != 3:
        raise ValueError('unsupported archive or missing BSA name tables')
    rec = _DIRECTORY[version]
    at = table + rec.size * folders
    strings = at + folders + dirs + count * _FILE.size
    names_start = strings
    end = strings + names
    if (table < _HEADER.size or end > len(blob) or count > 2_000_000 or folders > count + 1
            or names > 128 * 1024 * 1024 or count > names):
        raise ValueError('invalid or oversized BSA tables')
    paths = set()
    for idx in range(folders):
        row = rec.unpack_from(blob, table + idx * rec.size)
        num, offset = row[1], row[-1]
        if at >= names_start or offset not in (at, at + names):
            raise ValueError('invalid BSA folder offset')
        size = blob[at]
        at += 1
        if not size or at + size + num * _FILE.size > names_start or blob[at + size - 1]:
            raise ValueError('invalid BSA folder length')
        folder = text(blob[at:at + size]).replace('\\', '/').casefold().strip('/')
        at += size
        for _ in range(num):
            _, packed, start = _FILE.unpack_from(blob, at)
            at += _FILE.size
            if start < end or start + (packed & 0x3FFFFFFF) > len(blob):
                raise ValueError('BSA data outside archive')
            stop = blob.find(b'\0', strings, min(end, strings + 1025))
            if stop <= strings:
                raise ValueError('missing BSA filename')
            raw = blob[strings:stop]
            strings = stop + 1
            if raw.lower().endswith((b'.nif', b'.pex', b'.hkx')):
                paths.add((folder + '/' + text(raw).casefold()).lstrip('/'))
            count -= 1
    # Some official archives pad the filename table with zeroes to alignment.
    if count or any(blob[strings:end]) or at != names_start:
        raise ValueError('BSA size or count mismatch')
    return paths


class Configuration:
    """Recheck these documents separately from the Bridge order and file projection."""

    def __init__(self):
        self.inputs = {}

    @staticmethod
    def _read(path):
        if path.is_symlink() or path.resolve() != path.absolute():
            raise ValueError('redirected archive configuration')
        try:
            with path.open('rb') as stream:
                data = stream.read(4 * 1024 * 1024 + 1)
        except FileNotFoundError:
            return None
        if len(data) > 4 * 1024 * 1024:
            raise ValueError('oversized archive configuration')
        return data

    def lines(self, path):
        if path not in self.inputs:
            self.inputs[path] = self._read(path)
        raw = self.inputs[path] or b''
        coding = 'utf-16' if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'
        return raw.decode(coding).casefold().splitlines()

    def recheck(self):
        for path, before in self.inputs.items():
            if self._read(path) != before:
                raise ValueError(f'archive configuration changed during read: {path}')


def configured_archives(game, profile, vr, documents):
    """Read the usual game and local profile Archive keys with later overrides."""
    layers = [game / ('Skyrim.ini' if vr else 'Skyrim_Default.ini'),
              profile / ('SkyrimVR.ini' if vr else 'Skyrim.ini'), profile / 'SkyrimCustom.ini']
    entries = {}
    for path in layers:
        section = ''
        for line in documents.lines(path):
            line = line.split(';', 1)[0].strip()
            if line.startswith('['):
                section = line
            key, sep, val = line.partition('=')
            if section == '[archive]' and sep and re.fullmatch('sresourcearchivelist[0-9]*', key.strip()):
                entries[key.strip()] = [v.strip() for v in val.split(',') if v.strip()]
    return set().union(*entries.values())


def source(name, listed, plugins, *, vr=False, hints=()):
    """Evidence for a candidate, never a claim about the running archive set."""
    if name in listed:
        return 'ini'
    if vr and name == 'skyrim_vr - main.bsa' and name in hints and 'skyrimvr.esm' in plugins:
        return 'vr_primary_and_archives_txt'
    stem = Path(name).stem.removesuffix(' - textures')
    if any(stem + ext in plugins for ext in ('.esp', '.esl', '.esm')):
        return 'plugin_stem'
    return None


def enabled(name, listed, plugins, **options):
    return source(name, listed, plugins, **options) is not None
