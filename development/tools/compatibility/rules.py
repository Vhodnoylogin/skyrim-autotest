"""Compare saved plugin order, provider declarations and effective records."""
from collections import Counter, defaultdict
import re

ACTIVE = {'starred', 'implicit'}
_CRITICAL = re.compile(rb'\[critical\]\s+([A-Za-z0-9 ._()+-]{1,191}\.es[pml]) is not (?:installed or )?enabled\b', re.I)
_FORM = re.compile(r'(?P<form>(?:0x)?[0-9a-f]+)\s*~\s*(?P<name>[^|,~;/\\]+?\.es[plm])(?=\s*[,|+\-]|$)', re.I)


def primaries(vr=False):
    from skyrim_autotest.copied_profile import _IMPLICIT_SE_MASTERS
    return _IMPLICIT_SE_MASTERS | ({'skyrimvr.esm'} if vr else set())


def _unknown_plugins(rows):
    return [row['plugin'] for row in rows if row['state'] == 'unknown']


def order(profile, errors, *, vr=False):
    """Document availability and logical consistency are independent."""
    rows = profile['plugins']
    required = primaries(vr)
    if not profile['complete']:
        errors('gap', 'partial_documents', profile['profile'])
    if not rows or not any(row['state'] in ACTIVE for row in rows):
        errors('gap', 'no_active_order', profile['profile'])
    unknown = _unknown_plugins(rows)
    if unknown:
        # An explicit unstarred primary is distinct from an omitted, implicit
        # one. Preserve the exporter's state and point to both source lines.
        explicit = [
            {k: row[k] for k in ('plugin', 'pluginsLine', 'loadOrderLine')}
            for row in rows
            if row['state'] == 'unknown' and row['plugin'].casefold() in required
            and row.get('marker') == '' and row.get('pluginsLine') and row.get('loadOrderLine')
        ]
        details = {'unstarredPrimaries': explicit} if explicit else {}
        errors('gap', 'unknown_state', profile['profile'], files=unknown, **details)
    active = {}
    for row in rows:
        if row['state'] not in ACTIVE:
            continue
        key = row['plugin'].casefold()
        if key in active:
            errors('error', 'duplicate_active', row['plugin'])
        if not row.get('loadOrderLine'):
            errors('gap', 'missing_load_order', row['plugin'])
        if row['state'] == 'starred' and not row.get('pluginsLine'):
            errors('gap', 'missing_star_line', row['plugin'])
        active[key] = row
    missing = sorted(required - active.keys())
    if missing:
        errors('gap', 'missing_primary_order', profile['profile'], files=missing)
    ordered = sorted(active, key=lambda k: active[k].get('loadOrderLine') or float('inf'))
    marked = [key for key in ordered if active[key].get('pluginsLine') and active[key].get('loadOrderLine')
              and active[key]['state'] == 'starred']
    by_plugins = sorted(marked, key=lambda k: active[k]['pluginsLine'])
    if marked != by_plugins:
        i = next(n for n, (a, b) in enumerate(zip(marked, by_plugins)) if a != b)
        errors('gap', 'order_disagreement', profile['profile'],
               loadorder=active[marked[i]]['plugin'], plugins=active[by_plugins[i]]['plugin'])
    return {key: active[key] for key in ordered}


def masters(active, records, errors, *, plugin_rows=()):
    unknown = {name.casefold() for name in _unknown_plugins(plugin_rows)}
    count = 0
    for name, plugin in records.items():
        for master in plugin.masters:
            count += 1
            if master not in active and master in unknown:
                errors('gap', 'unknown_master_state', plugin.name, master=master)
            elif master not in active:
                errors('error', 'inactive_master', plugin.name, master=master)
            elif master not in records:
                errors('gap', 'unreadable_master', plugin.name, master=master)
            elif (active[master].get('loadOrderLine') and active[name].get('loadOrderLine')
                  and active[master]['loadOrderLine'] >= active[name]['loadOrderLine']):
                errors('error', 'late_master', plugin.name, master=master)
    return count


def diagnostics(blob):
    """Only explicit diagnostics imply a likely dependency. Never execute a DLL."""
    return sorted({m[1].decode('ascii').strip().casefold() for m in _CRITICAL.finditer(blob)})


def distributions(blob):
    """Only the distributed form is a target. Filters and exclusions are conditional."""
    raw = blob[:]
    if raw[:2] in (b'\xfe\xff', b'\xff\xfe'):
        source = raw.decode('utf-16')
    else:
        source = raw.decode('utf-8-sig')
    for number, line in enumerate(source.splitlines(), 1):
        line = line.split(';', 1)[0].strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        target = line.partition('=')[2].partition('|')[0]
        for match in _FORM.finditer(target):
            if target[:match.start()].rstrip().endswith(('-', '!')):
                continue
            yield number, match['name'].strip().casefold(), int(match['form'], 16)


def distribution_issues(rows, active, plugins, emit, forms=None):
    groups = defaultdict(lambda: defaultdict(set))
    for path, assignments in rows:
        for line, name, fid in assignments:
            if name not in active:
                rule = 'distribution_inactive'
            elif name in plugins and plugins[name].light and fid > 0xfff:
                rule = 'distribution_light_range'
            elif forms is not None and forms.status((name, fid)) in ('missing', 'deleted'):
                rule = 'distribution_missing_target'
            else:
                continue
            groups[rule, name][path].add((line, fid))
    for (rule, name), paths in sorted(groups.items()):
        examples = [dict(path=p, line=n, form=f'{form_id:X}')
                    for p in sorted(paths) for n, form_id in sorted(paths[p])[:3]]
        emit('review' if rule == 'distribution_inactive' else 'risk', rule, name,
             plugin=name, count=sum(len(s) for s in paths.values()), files=sorted(paths), examples=examples[:5])


def form(key):
    return f'{key[0]}:{key[1]:06X}'


def _model_hints(paths, available):
    """Literal requests stay unresolved even if another weight or suffix exists."""
    weights, suffixed = {}, {}
    for path in paths:
        if path.endswith(('_0.nif', '_1.nif')):
            other = path[:-5] + ('1' if path[-5] == '0' else '0') + '.nif'
            if other in available:
                weights[path] = other
        elif not path.endswith('.nif') and path + '.nif' in available:
            suffixed[path] = path + '.nif'
    return dict(oppositeWeight=weights, withNifExtension=suffixed)


def content(plugins, available, emit, *, vr=False, model_refs=None):
    """Resolve references in the source file's own MAST space before applying overrides."""
    winning = {}
    lost, missing, meshes, scripts = defaultdict(list), defaultdict(list), defaultdict(set), defaultdict(list)
    for plugin in plugins.values():
        for identity, item in plugin.entries.items():
            prev = winning.get(identity)
            if (prev and not item.deleted and item.attachments is not None
                    and prev[1].attachments and not prev[1].deleted):
                for script in prev[1].attachments - item.attachments:
                    lost[identity, script] = (prev[0], item.kind)
            winning[identity] = plugin.name, item
    removed = defaultdict(list)
    absent = defaultdict(list)
    for (identity, script), (earlier, kind) in lost.items():
        winner, item = winning[identity]
        if not item.deleted and item.attachments is not None and script not in item.attachments:
            removed[winner, earlier, kind, script].append(form(identity))
    base = primaries(vr)
    for (winner, earlier, kind, script), identities in removed.items():
        vanilla = earlier.casefold() in base
        emit('review' if vanilla else 'risk', 'base_script_change' if vanilla else 'script_override',
             winner, previous=earlier, record=kind, script=script,
             count=len(identities), examples=identities[:3])
    other, referenced = defaultdict(list), set()
    for identity, (source, item) in winning.items():
        if item.deleted or item.attachments is None:
            continue
        for script in item.attachments:
            scripts[script].append(form(identity))
            if f'scripts/{script}.pex' not in available:
                absent[script, source, item.kind, source.casefold() in base].append(form(identity))
        for field, path in item.models:
            if model_refs is not None:
                model_refs.setdefault(path, dict(record=item.kind, form=form(identity), field=field, source=source))
            if item.kind != 'ARMA' and source.casefold() not in base and path not in available:
                other[source, item.kind].append((path, form(identity), field))
        if item.kind != 'ARMO':
            continue
        for ref in item.links:
            referenced.add(ref)
            entry = winning.get(ref)
            if entry is None or entry[1].deleted or entry[1].kind != 'ARMA':
                missing[source].append((form(identity), form(ref)))
            elif entry[1].attachments is not None:
                for path in entry[1].links:
                    if path not in available:
                        origin = plugins.get(ref[0]) if ref[0] in base else None
                        first = origin.entries.get(ref) if origin else None
                        inherited = bool(first and first.kind == 'ARMA' and path in first.links)
                        meshes[entry[0], inherited].add((path, form(ref)))
    for ref, (source, item) in winning.items():
        if (item.kind == 'ARMA' and ref not in referenced and source.casefold() not in base
                and not item.deleted and item.attachments is not None):
            other[source, 'ARMA'].extend((path, form(ref), field) for field, path in item.models
                                         if path not in available)
    for (source, kind), records in other.items():
        if not records:
            continue
        paths = sorted({p for p, _, _ in records})
        emit('review', 'other_model_reference', source, record=kind, count=len(paths),
             references=len(records), paths=paths, examples=[dict(path=p, form=f, field=k)
             for p, f, k in records[:6]], **_model_hints(paths, available))
    for name, refs in missing.items():
        emit('risk', 'missing_arma', name, count=len(refs), examples=refs[:4])
    for (name, inherited), pairs in meshes.items():
        paths = sorted({path for path, _ in pairs})
        emit('review' if inherited else 'risk', 'base_model_reference' if inherited else 'missing_model',
             name, count=len(paths), paths=paths, references=len(pairs),
             examples=[{'model': p, 'arma': key} for p, key in sorted(pairs)[:4]],
             **_model_hints(paths, available))
    for (script, source, kind, original), refs in sorted(absent.items()):
        emit('review' if original else 'risk', 'base_script_unresolved' if original else 'missing_script',
             script, plugin=source, record=kind, count=len(refs), examples=refs[:5], forms=refs)
    return set(scripts), Counter(entry.kind for _, entry in winning.values() if not entry.deleted)


def generators(winners, layers, emit):
    """Inventory visible behavior outputs. A folder name cannot prove generation or freshness."""
    tools = ('nemesis', 'fnis', 'pandora', 'dyndolod', 'texgen', 'synthesis', 'bodyslide')
    candidates = {layer['name'] for layer in layers
                  if any(t in layer['name'].casefold() for t in tools)}
    counts = Counter()
    overrides = Counter()
    for name, providers in winners.items():
        if name.startswith('meshes/') and name.endswith('.hkx') and '/behaviors/' in name:
            counts[providers[0]['name']] += 1
            for lower in providers[1:]:
                if lower['name'] in candidates and providers[0]['name'] not in candidates:
                    overrides[lower['name'], providers[0]['name']] += 1
    for (source, owner), count in overrides.items():
        emit('review', 'behavior_output_shadowed', source, winner=owner, count=count)
    return dict(candidates=sorted(candidates), behaviorFiles=sum(counts.values()), sources=dict(counts),
                freshness='unverified')
