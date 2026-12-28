"""Resolve file-local FormIDs before comparing overrides or checking Papyrus bindings."""
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations

from .declarations import Scripts
from .rules import form, primaries


class Forms:
    def __init__(self, plugins):
        self.plugins = plugins
        self.overrides = {}
        for p in plugins.values():
            self.overrides.update(p.overrides)

    def status(self, ref):
        if not ref or ref[0] not in self.plugins:
            return 'unresolved'
        if ref in self.overrides:
            return 'present' if self.overrides[ref] else 'deleted'
        storage = self.plugins[ref[0]].own
        if ref[1] not in storage:
            # The player reference is created by the engine, not a TES4 REFR.
            if ref == ('skyrim.esm', 0x14):
                return 'engine'
            return 'missing'
        return 'present' if storage[ref[1]] else 'deleted'


def _type(declared):
    base = declared.removesuffix('[]')
    return {'string': 2, 'int': 3, 'float': 4, 'bool': 5}.get(base, 1) + (10 if base != declared else 0)


def _properties(entry):
    return {(binding.scope, binding.name, prop.name): (prop.kind, prop.values)
            for binding in entry.bindings for prop in binding.properties}


def _display(prop):
    kind, values = prop
    if kind == 1 and values:
        target, alias = values[0]
        return dict(target=form(target) if target else None, alias=alias)
    if kind in (3, 4, 5):
        return values[0].hex()
    return dict(kind=kind, elements=len(values))


def audio_order(plugins, emit):
    """Detect a pair of sound providers in reverse MAST order with shared overrides."""
    audio = {b'SNDR', b'SOUN', b'SNCT', b'SOPM', b'ASPC', b'FSTP', b'IPDS'}
    positions = {name: i for i, name in enumerate(plugins)}
    sounds = {name: {key for key, tag in p.overrides.items() if tag in audio}
              for name, p in plugins.items()}
    for name, plugin in plugins.items():
        if not sounds[name]:
            continue
        masters = [key for key in plugin.masters if sounds.get(key)]
        for a, b in combinations(masters, 2):
            common = sounds[a] & sounds[b]
            linked = common & sounds[name]
            if linked and positions[a] > positions[b]:
                emit('review', 'sound_patch_master_order', plugin.name, declared=[a, b], loaded=[b, a],
                     shared=len(common), patchOverrides=len(linked), count=len(common - linked),
                     examples=[form(k) for k in sorted(common - linked)[:4]])


def differences(chains, emit):
    """Report both an intermediate change and whether its winner survived."""
    changes = defaultdict(list)
    for identity, chain in chains.items():
        if len(chain) < 2:
            continue
        final_name, final = chain[-1]
        if final.deleted or final.attachments is None:
            continue
        if final.kind == 'ARMA' and any(item.links != final.links for _, item in chain):
            changes['armor_model_history', final_name, identity[0], 'ARMA', 'model', 'paths', True].append(
                dict(form=form(identity), versions=[dict(plugin=src, paths=list(item.links),
                     deleted=item.deleted) for src, item in chain]))
        for (earlier, before), (source, after) in zip(chain, chain[1:]):
            if before.deleted or after.deleted or None in (before.attachments, after.attachments):
                continue
            if before.npc and after.npc and source == final_name:
                for i, field in enumerate(('RNAM', 'VTCK')):
                    if before.npc[i] == after.npc[i]:
                        continue
                    def snapshot(item):
                        value, template = item.npc[i], item.npc[2]
                        return dict(value=form(value) if value else None,
                                    template=form(template) if template else None,
                                    inheritTraits=item.npc[3])
                    history = [dict(plugin=owner, **snapshot(item))
                               for owner, item in chain if item.npc and not item.deleted]
                    changes['npc_override', source, earlier, 'NPC_', '', field, True].append(
                        dict(form=form(identity), editor=after.editor or before.editor,
                             before=snapshot(before), after=snapshot(after), history=history,
                             returnsToFirst=history[0]['value'] == history[-1]['value']))
            if not (before.bindings and after.bindings):
                continue
            prev, next_ = _properties(before), _properties(after)
            # Several aliases can contribute to the same bounded list of examples.
            # Walk the original bindings in file order so the sample is repeatable.
            for key in prev:
                if key not in next_ or prev[key] == next_[key]:
                    continue
                scope, cls, prop = key
                changes['vmad_value_change', source, earlier, after.kind, cls, prop, source == final_name].append(
                    dict(form=form(identity), scope=scope, before=_display(prev[key]), after=_display(next_[key])))
    for (code, winner, prev, kind, cls, prop, last), values in sorted(changes.items()):
        emit('review', code, winner, previous=prev, record=kind, scriptClass=cls, field=prop,
             finalOverride=last, count=len(values), examples=values[:8],
             **(dict(forms=[row['form'] for row in values],
                     returned=[row['form'] for row in values if row['returnsToFirst']])
                if code == 'npc_override' else {}))


def audit(plugins, forms, assets, emit, *, vr=False):
    chains = defaultdict(list)
    base = primaries(vr)
    partial = Counter()
    for p in plugins.values():
        for identity, item in p.entries.items():
            if item.kind in ('NPC_', 'ARMA') or item.bindings or identity in chains:
                chains[identity].append((p.name, item))
        for (record, reason), ids in p.partial.items():
            partial[record] += len(ids)
            emit('review', 'vmad_extension_unknown', p.name, record=record, reason=reason,
                 count=len(ids), examples=[f'{n:08X}' for n in ids[:3]])
    audio_order(plugins, emit)
    differences(chains, emit)
    scripts = Scripts(assets)
    hierarchy = lru_cache(None)(scripts.hierarchy)
    problems, counts = defaultdict(list), Counter()
    for identity, chain in chains.items():
        source, entry = chain[-1]
        if entry.deleted or entry.attachments is None:
            continue
        for binding in entry.bindings:
            cls = binding.name
            scope = binding.scope.split(':')[0]
            counts[scope] += 1
            path = f'scripts/{cls}.pex'
            def issue(code, **evidence):
                problems[code, source, entry.kind, cls, scope].append(
                    dict(form=form(identity), binding=binding.scope, **evidence))
            if path not in assets:
                if scope != 'direct':
                    issue('missing_fragment_script' if scope == 'fragment' else 'missing_alias_script')
                else:
                    counts['missingDirectBase' if source.casefold() in base else 'missingDirect'] += 1
                props, functions, limit = {}, set(), cls
            else:
                props, functions, limit = hierarchy(cls)
                if limit and limit != cls:
                    issue('missing_pex_ancestor', ancestor=limit)
                if binding.function and not limit and binding.function not in functions:
                    issue('fragment_entry_missing', name=binding.function)
            for prop in binding.properties:
                counts['properties'] += 1
                declared = props.get(prop.name)
                if declared is None and not limit:
                    issue('undeclared_property', property=prop.name, kind=prop.kind)
                elif declared and prop.kind and _type(declared) != prop.kind:
                    issue('property_type_mismatch', property=prop.name, declared=declared, kind=prop.kind)
                if prop.kind not in (1, 11):
                    continue
                for index, (target, alias) in enumerate(prop.values):
                    if target is None:
                        continue
                    counts['references'] += 1
                    status = forms.status(target)
                    if status == 'engine':
                        counts['engineReferences'] += 1
                    elif (status == 'missing' and alias == -1 and prop.kind == 1 and prop.name == 'playerref'
                          and target == (source.casefold(), 0x14) and not plugins[target[0]].masters):
                        # Without any MAST, local zero can equally denote a raw engine PlayerRef.
                        issue('ambiguous_player_reference', property=prop.name, alias=alias, raw='00000014',
                              target=form(target), status=status)
                    elif status != 'present':
                        code = 'invalid_vmad_index' if target[0] == '' else 'missing_vmad_target'
                        issue(code, property=prop.name, index=index, alias=alias,
                              target=form(target) if target[0] else f'{target[1]:08X}', status=status)
    for (rule, source, tag, cls, scope), rows in sorted(problems.items()):
        review = source.casefold() in base or rule in (
            'missing_pex_ancestor', 'fragment_entry_missing', 'ambiguous_player_reference')
        level = 'review' if review else 'risk'
        emit(level, rule, source, record=tag, scriptClass=cls, scope=scope,
             count=len(rows), examples=rows[:6], properties=sorted({r['property'] for r in rows if 'property' in r}),
             targets=sorted({r['target'] for r in rows if 'target' in r}))
    return dict(counts, classesRead=sum(bool(v) for v in scripts.loaded.values()),
                unknownTails=dict(partial)), scripts
