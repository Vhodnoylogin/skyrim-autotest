"""Inspect active, profile-specific OAR, distribution, seasonal and physics configuration."""
from collections import Counter, defaultdict
import json
import re
from xml.etree import ElementTree as ET

from .assets import normalized

OAR = '/animations/openanimationreplacer/'
DSD = 'skse/plugins/dynamicstringdistributor/'
WIND = 'skse/plugins/dynamicwind/trees/'
SEASONS = 'skse/plugins/po3_seasonsofskyrim.ini'
OBODY = 'skse/plugins/obody_presetdistributionconfig.json'


def _key(name):
    return re.sub('[^a-z0-9]+', '', name.lower().removesuffix('.dll'))


def _nodes(value, location='$'):
    """A disabled branch disables every nested condition and variant."""
    if isinstance(value, dict) and not value.get('disabled'):
        yield location, value
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                yield from _nodes(item, f'{location}.{key}')
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _nodes(item, f'{location}[{i}]')


def _oar(doc, path, assets, dlls, hkx, issue, summary):
    for loc, node in _nodes(doc):
        required = node.get('requiredPlugin')
        condition = node.get('condition')
        if isinstance(required, str) and isinstance(condition, str) and required:
            summary['enabledConditions'] += 1
            if _key(required) not in dlls:
                issue('oar_extension_unresolved', required, path, condition=condition,
                      location=loc, animations=hkx, negated=bool(node.get('negated')))
            elif _key(required).endswith('iedconditionextensions') and not dlls.intersection(
                    ('immersiveequipmentdisplays', 'immersiveequipmentdisplaysvr', 'ied', 'iedvr')):
                issue('oar_secondary_dependency', 'Immersive Equipment Displays', path,
                      condition=condition, extension=required, location=loc)
        folder = node.get('path')
        if not isinstance(folder, str) or not isinstance(node.get('variants'), list):
            continue
        for i, item in enumerate(node['variants']):
            if not isinstance(item, dict) or item.get('disabled'):
                continue
            filename = item.get('filename')
            if not isinstance(filename, str) or not filename:
                continue
            summary['enabledVariants'] += 1
            target = normalized(folder.rstrip('/\\') + '/' + filename)
            if target not in assets:
                issue('oar_variant_missing', assets.files[path][0]['name'], path, target=target,
                      project=node.get('projectName'), location=f'{loc}.variants[{i}]')


def _ini(data):
    section, values = '', {}
    for line in data.decode('utf-8-sig').splitlines():
        line = line.split(';', 1)[0].strip()
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].lower()
        elif '=' in line:
            key, val = line.split('=', 1)
            values[section + '/' + key.strip().lower()] = val.strip()
    return values


def _seasons(providers, read, emit):
    top = read('seasons', providers[0], lambda blob: _ini(blob[:]))
    for source in providers[1:]:
        old = read('seasons', source, lambda blob: _ini(blob[:]))
        if top is None or old is None:
            continue
        fields = {k: dict(current=top.get(k), lower=old.get(k))
                  for k in sorted(top.keys() | old.keys()) if top.get(k) != old.get(k)}
        if fields:
            emit('review', 'season_settings_differ', SEASONS, winner=providers[0]['name'],
                 lower=source['name'], fields=fields, count=len(fields))


def _suspect(text):
    return isinstance(text, str) and ('\ufffd' in text or re.search(
        r'(?:(?:[РС][^\s]){4}|(?:[ÐÑ][^\s]){3})', text) is not None)


def _strings(blob):
    data = json.loads(blob.decode('utf-8-sig', 'replace'))
    return [i for i, item in enumerate(data if isinstance(data, list) else [data])
            if isinstance(item, dict) and _suspect(item.get('string'))]


def _physics(blob):
    if b'<!DOCTYPE' in blob.upper() or b'<!ENTITY' in blob.upper():
        raise ValueError('external XML declarations unsupported')
    try:
        ET.fromstring(blob)
    except (ET.ParseError, LookupError) as exc:
        return str(exc)
    return ''


def _json(blob):
    try:
        return json.loads(blob.decode('utf-8-sig'))
    except RecursionError as exc:
        raise ValueError('nested configuration') from exc


def inspect(assets, active, forms, read, emit):
    files = assets.files
    dlls = {_key(p.rsplit('/', 1)[1]) for p in files
            if p.startswith('skse/plugins/') and p.endswith('.dll') and p.count('/') == 2}
    groups = defaultdict(list)
    summary = Counter()
    animations = Counter()
    for key in files.keys() | assets.locations.keys():
        if OAR in key and key.endswith('.hkx'):
            folder = key.rsplit('/', 1)[0]
            while OAR in folder:
                animations[folder] += 1
                folder = folder.rsplit('/', 1)[0]

    def issue(rule, subject, path, **data):
        groups[rule, subject].append(dict(path=path, **data))

    for path, providers in files.items():
        if path == SEASONS and len(providers) > 1:
            _seasons(providers, read, emit)
        elif path == OBODY and len(providers) > 1:
            emit('review', 'preset_distribution_shadowed', path, winner=providers[0]['name'],
                 alternatives=[item['name'] for item in providers[1:]])
        elif OAR in path and path.endswith(('/config.json', '/user.json')):
            folder = path.rsplit('/', 1)[0]
            if path.endswith('/config.json') and folder + '/user.json' in files:
                continue
            summary['animationConfigs'] += 1
            doc = assets.extract(path, 'oar', _json)
            try:
                _oar(doc, path, assets, dlls, animations[folder], issue, summary)
            except (ValueError, RecursionError) as exc:
                assets.limits['oar', str(exc)].add(path)
        elif path.startswith(DSD) and path.endswith('.json'):
            plugin = path[len(DSD):].split('/')[0]
            if plugin in active:
                summary['translations'] += 1
                for row in assets.extract(path, 'translation', _strings, limit=32 << 20) or ():
                    issue('translation_encoding', plugin, path, index=row)
        elif path.startswith(WIND) and path.endswith('.json'):
            summary['windConfigs'] += 1
            doc = assets.extract(path, 'wind', _json)
            for loc, fields in _nodes(doc):
                match = re.fullmatch(r'\s*(?:0x)?([0-9a-f]{1,8})\s*~\s*([^/\\~]+\.es[plm])\s*',
                                     str(fields.get('FormID', '')), re.I)
                if match:
                    name = match[2].casefold()
                    status = forms.status((name, int(match[1], 16))) if name in active else 'inactive'
                    if status not in ('present', 'engine'):
                        issue('wind_target_unresolved', name, path, form=match[1], status=status, location=loc)
        elif path.startswith(('meshes/', 'skse/plugins/hdtphysicsextensions/', 'skse/plugins/hdtskinnedmeshconfigs/')) and path.endswith('.xml'):
            summary['physicsXmlCandidates'] += 1
            error = assets.extract(path, 'xml', _physics)
            if error:
                issue('xml_not_well_formed', providers[0]['name'], path, reason=error)
    for (code, subject), rows in sorted(groups.items()):
        level = 'risk' if code in ('oar_variant_missing', 'xml_not_well_formed') else 'review'
        emit(level, code, subject, count=len(rows), files=sorted({x['path'] for x in rows}),
             examples=rows[:12], conditions=dict(Counter(r['condition'] for r in rows if 'condition' in r)))
    return dict(summary)
