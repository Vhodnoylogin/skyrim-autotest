"""Optional installer evidence. Read metadata, never execute an installer or extract files."""
from collections import Counter
from io import BytesIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import crc32

from .assets import normalized

ZIP_LIMIT = 16 << 20
EXTENSIONS = ('.dll', '.pex', '.esm', '.esp', '.esl', '.bsa', '.swf', '.nif', '.dds', '.hkx')


def _required(archive):
    """Only unconditional files, preserving the root containing the module's fomod/."""
    names = {}
    for entry in archive.infolist():
        if entry.is_dir():
            continue
        key = normalized(entry.filename)
        if key in names:
            raise ValueError('duplicate ZIP path')
        names[key] = entry
    suffix = 'fomod/moduleconfig.xml'
    docs = [p for p in names if p == suffix or p.endswith('/' + suffix)]
    if not docs:
        return None
    if len(docs) > 1 or names[docs[0]].file_size > 2 << 20:
        raise ValueError('ambiguous or oversized module configuration')
    buf = archive.read(names[docs[0]])
    if b'<!DOCTYPE' in buf.replace(b'\0', b'').upper():
        raise ValueError('DTD not supported')
    config = ET.fromstring(buf)
    base = docs[0][:-len(suffix)]
    wanted = {}
    for group in config:
        if group.tag.rsplit('}', 1)[-1] != 'requiredInstallFiles':
            continue
        for child in group:
            tag = child.tag.rsplit('}', 1)[-1]
            if tag not in ('folder', 'file') or 'source' not in child.attrib:
                continue
            raw = child.get('source').strip('\\/')
            source = base + normalized(raw)
            dest = child.get('destination', raw)
            folder = tag == 'folder'
            if folder:
                prefix = source.rstrip('/') + '/' if source else ''
                keys = [n for n in names if n.startswith(prefix)]
            else:
                keys = [source] if source in names else []
            for key in keys:
                if folder:
                    target = dest.rstrip('\\/') + '/' + key[len(prefix):]
                else:
                    target = dest + key.rsplit('/', 1)[-1] if not dest or dest.endswith(('\\', '/')) else dest
                path = normalized(target.lstrip('/\\'))
                if path.endswith(EXTENSIONS):
                    wanted[path] = key
    return wanted


def _metadata(index, layer, cache):
    path = str(Path(layer['path']) / 'meta.ini')
    key = ('package_meta', path)
    if key not in cache:
        _, _, raw = index.read_input(path, limit=2 << 20)
        data = {}
        for line in (raw or b'').decode('utf-8-sig', 'replace').splitlines():
            if line.startswith('[') and line.casefold() != '[general]':
                break
            name, sep, text = line.partition('=')
            if sep and name in ('version', 'installationFile', 'modid'):
                data[name] = text.strip().strip('"')
        cache[key] = data
    return cache[key]


def _seven_entries(raw):
    for block in re.split(r'\r?\n\r?\n', raw):
        items = dict(s.split(' = ', 1) for s in block.splitlines() if ' = ' in s)
        crc, size = items.get('CRC', ''), items.get('Size', '')
        if 'Path' in items and re.fullmatch('[0-9a-fA-F]{8}', crc) and size.isdecimal():
            yield items['Path'], int(size), int(crc, 16)


def _pin_listing(index, path):
    """Require Bridge to register the actual input for its final recheck."""
    limit = 512 << 20
    if hasattr(index, 'checksums'):
        rows = list(index.checksums([path], limit=limit))
        if len(rows) != 1 or rows[0][0] != path or rows[0][3] is not None:
            raise ValueError('Bridge could not pin the selected archive')
        digest = rows[0][1]
    else:
        digest = index.read_input(path, limit=limit, crc_only=True)[0]
    if not isinstance(digest, str) or not re.fullmatch('[0-9a-fA-F]{64}', digest):
        raise ValueError('Missing or unreadable archive')
    return digest


def checked_listings(listings):
    """Host-provided 7z -slt metadata keyed by archive basename. No executable or file paths."""
    if listings is None:
        return {}
    if not isinstance(listings, dict):
        raise ValueError('Expected a mapping of trusted 7z listings')
    selected = {}
    for name, entry in listings.items():
        if (not isinstance(name, str) or any(c in name for c in ('/', '\\', ':', '\0'))
                or not name.casefold().endswith('.7z') or name.casefold() in selected
                or not isinstance(entry, tuple) or len(entry) != 2
                or not isinstance(entry[0], str) or not re.fullmatch('[0-9a-fA-F]{64}', entry[0])
                or not isinstance(entry[1], str) or not entry[1].strip()):
            raise ValueError('Expected a unique .7z basename, SHA-256 and listing text')
        selected[name.casefold()] = (entry[0].lower(), entry[1])
    return selected


def _seven_matches(index, assets, listing, package, source, emit):
    key = 'archive_list', str(package)
    if key not in assets.cache:
        digest = _pin_listing(index, str(package))
        if digest.lower() != listing[0]:
            raise ValueError('Archive digest differs from the supplied listing')
        assets.cache[key] = digest, tuple(_seven_entries(listing[1]))
    rows = {}
    digest, entries = assets.cache[key]
    for path, size, crc in entries:
        if not path.lower().endswith(('.esp', '.esm', '.esl', '.dll', '.pex')):
            continue
        base = path.casefold().replace('\\', '/').split('/')[-1]
        prefix = 'scripts/' if base.endswith('.pex') else 'skse/plugins/' if base.endswith('.dll') else ''
        name = prefix + base
        providers = assets.files.get(name)
        if not providers or providers[0]['size'] != size:
            continue
        installed = assets.extract(name, 'installerCrc', crc32, limit=64 << 20)
        if installed == crc:
            rows.setdefault(name, []).append(dict(member=path, bytes=size, crc32=f'{crc:08X}',
                                                provider=providers[0]['name']))
    emit('review', 'installer_member_evidence', source, package=package.name, sha256=digest, matches=rows,
         basis='file name, size and CRC32 only')


def inspect(index, profile, assets, emit, listings):
    folder = Path(index.saved['paths']['downloads'])
    providers, counts = {}, Counter()
    seen = set()
    for layer in index.layers(profile):
        if layer['kind'] != 'mod':
            continue
        source = layer['name']
        try:
            meta = _metadata(index, layer, assets.cache)
            providers[source] = meta
            archive = meta.get('installationFile', '')
            if not archive or any(x in archive for x in ('/', '\\', ':', '\0')) or archive in ('.', '..'):
                continue
            package = folder / archive
            if archive.casefold() in listings:
                seen.add(archive.casefold())
                try:
                    _seven_matches(index, assets, listings[archive.casefold()], package, source, emit)
                except (ValueError, OSError) as exc:
                    emit('gap', 'installer_read_limit', source, package=archive, reason=str(exc))
            if package.suffix.casefold() != '.zip':
                continue
            key = 'fomod', str(package)
            if key not in assets.cache:
                if not package.is_file() or package.stat().st_size > ZIP_LIMIT:
                    counts['zipUnavailableOrLarge'] += 1
                    continue
                _, _, blob = index.read_input(str(package), limit=ZIP_LIMIT)
                if blob is None:
                    raise ValueError('ZIP disappeared')
                with ZipFile(BytesIO(blob)) as z:
                    assets.cache[key] = _required(z)
            counts['zipScanned'] += 1
            expected = assets.cache[key]
            if expected is None:
                continue
            counts['fomod'] += 1
            absent = sorted(name for name in expected if name not in assets)
            if absent:
                emit('risk', 'required_install_file_unresolved', source,
                     archive=archive, count=len(absent), paths=absent,
                     members=[expected[n] for n in absent])
        except (BadZipFile, OSError, ValueError, RuntimeError, ET.ParseError, LookupError) as exc:
            emit('review', 'installer_read_limit', source, reason=str(exc))
    for missing in sorted(listings.keys() - seen):
        emit('review', 'installer_not_linked', missing)
    return providers, dict(counts)
