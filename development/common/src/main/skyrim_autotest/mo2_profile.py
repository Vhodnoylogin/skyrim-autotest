"""Dependency-free readers for physical MO2 profiles, also used by Bridge Research."""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat


FILES = ('modlist.txt', 'plugins.txt', 'loadorder.txt')
_IMPLICIT_SE_MASTERS = frozenset({
    'skyrim.esm', 'update.esm', 'dawnguard.esm', 'hearthfires.esm', 'dragonborn.esm',
})


def _name(value, *, plugin=False):
    if (not isinstance(value, str) or not 1 <= len(value) <= 256 or value != value.strip()
            or value in ('.', '..') or value[0] in '+-*#;'
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in value)
            or value.casefold().endswith('_separator')
            or plugin and re.search(r'\.(esm|esp|esl)$', value, re.I) is None):
        raise ValueError('Copied-profile policy requires exact names without paths, separators or control characters')
    return value


def _rows(data, *, mods):
    text = data.decode('utf-8-sig')
    rows = []
    seen = set()
    for line in text.splitlines(keepends=True):
        body = line.rstrip('\r\n')
        if not body.strip() or body.lstrip().startswith(('#', ';')):
            rows.append((line, None, None))
            continue
        if mods:
            if body[:1] not in ('+', '-', '*'):
                raise ValueError('Malformed copied/source modlist row')
            marker, name = body[0], body[1:]
            if marker == '*':
                # MO2's unmanaged game content is informational and cannot be
                # disabled through managed +/- mod rows. Keep it explicit.
                prefixes = ('DLC: ', 'Creation Club: ', 'Unmanaged: ')
                prefix = next((p for p in prefixes if name.startswith(p)), None)
                if prefix is None:
                    raise ValueError('Unknown unmanaged MO2 modlist row')
                _name(name[len(prefix):])
            elif name.casefold().endswith('_separator'):
                if not name or name != name.strip() or any(ord(c) < 32 or c in '/\\:' for c in name):
                    raise ValueError('Malformed mod separator')
            else:
                _name(name)
        else:
            marker, name = ('*', body[1:]) if body.startswith('*') else ('', body)
            _name(name, plugin=True)
        if name.casefold() in seen:
            raise ValueError('Duplicate copied/source profile row ignoring case')
        seen.add(name.casefold())
        rows.append((line, marker, name))
    return rows


def _qt(text):
    if text.startswith('@ByteArray(') and text.endswith(')'):
        text = text[11:-1]
    return text.replace('\\\\', '\\')


def _file_id(info):
    return info.st_dev, info.st_ino


def _metadata(info):
    # Python 3.12 Windows lstat/fstat can disagree on st_ctime_ns after writes;
    # their explicit birth time agrees. On other hosts ctime remains useful.
    return (*_file_id(info), info.st_size, info.st_mtime_ns,
            getattr(info, 'st_birthtime_ns', info.st_ctime_ns))


def order_documents(source, *, require_all=False):
    """Read raw MO2 order bytes within the confirmed physical profile."""
    limit = 4 * 1024 * 1024
    result = {}

    for name in FILES:
        path = source / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            if name == 'modlist.txt' or require_all:
                raise ValueError('Source profile is missing ' + name) from None
            continue
        if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or info.st_size > limit):
            raise ValueError('MO2 order document is not a bounded regular file: ' + name)
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
            if (len(raw) != info.st_size or _metadata(os.fstat(stream.fileno())) != _metadata(info)
                    or _metadata(path.lstat()) != _metadata(info)):
                raise ValueError('MO2 order document changed while reading: ' + name)
        result[name] = raw
    return result


def pinned_order_documents(profile, expected):
    """Return exactly the verified order bytes, including absence of optional order files."""
    info = profile.lstat()
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
            or profile.resolve() != profile.parent.resolve() / profile.name):
        raise ValueError('MO2 profile directory is linked or redirected')
    if type(expected) is not dict or 'modlist.txt' not in expected:
        raise ValueError('Preflight source profile order pins are missing')
    documents = order_documents(profile)
    observed = {name: sha256(raw).hexdigest() for name, raw in documents.items()}
    changed = (expected.keys() ^ observed.keys()) | {
        name for name in expected.keys() & observed.keys() if expected[name] != observed[name]}
    if changed:
        raise ValueError('MO2 profile order differs from preflight: ' + ', '.join(sorted(changed)))
    return documents


class RootBuilderError(ValueError):
    pass


def _fail(message):
    raise RootBuilderError(message)


def _canonical(path):
    return os.path.normcase(os.path.abspath(os.path.normpath(str(path))))


def _safe(path):
    path = Path(path)
    if not path.is_absolute():
        _fail('Root Builder paths must be explicit and absolute')
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                _fail('Root Builder scope contains a link/reparse point: ' + str(part))
    if _canonical(path.resolve()) != _canonical(path):
        _fail('Root Builder path resolves outside its explicit identity')
    return path


def _installed_mod_dirs(root):
    """Identify ordinary direct mod directories without reading their contents."""
    anchor = _safe(root)
    before = anchor.stat()
    if not stat.S_ISDIR(before.st_mode) or not before.st_ino:
        _fail('Copied profile requires an ordinary physical mods directory')
    dirs, folded = {}, set()
    for index, path in enumerate(anchor.iterdir()):
        if index >= 20000:
            _fail('Installed mod inventory exceeds its bound')
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            continue
        key = path.name.casefold()
        if key in folded or not info.st_ino:
            _fail('Ambiguous installed mod directory')
        folded.add(key)
        dirs[path.name] = [info.st_dev, info.st_ino]
    after = _safe(anchor).stat()
    if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
        _fail('Installed mods directory changed during inspection')
    return {'path': str(anchor), 'identity': [before.st_dev, before.st_ino], 'directories': dirs}
