"""Read-only saved-profile compatibility analysis for MO2 SE and VR."""
import sys

sys.dont_write_bytecode = True

import argparse
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from compatibility import archives, records, rules


ADVICE = {
    'active_file_missing': 'Find the exact plugin in enabled layers and check its winning file before changing load order.',
    'primary_file_missing': 'Verify the game Data folder and the installed base masters for this edition.',
    'missing_primary_order': 'Check both saved lists and implicit base masters. Missing order evidence does not prove file loss.',
    'inactive_master': 'Resolve the named dependency before loading the dependent plugin.',
    'late_master': 'Check saved order. The master must load before its dependent.',
    'order_disagreement': 'Compare starred entries with loadorder.txt and settle which profile export is current.',
    'light_formid_overflow': 'Check local FormIDs in xEdit. Use a corrected plugin matching its dependents and saves.',
    'inactive_light_formid_overflow': 'Keep this copy inactive until its own light FormIDs are corrected.',
    'distribution_light_range': 'Compare the assigned local ID with the active light plugin in xEdit.',
    'disabled_dll_companion': 'The DLL contains an explicit diagnostic. Check its companion plugin and startup conditions.',
    'distribution_inactive': 'Check if this distribution target is intentionally optional. Do not enable a mod on this evidence alone.',
    'script_override': 'Compare the earlier and winning VMAD lists in xEdit before choosing or writing a patch.',
    'base_script_change': 'Review the base-game script change against patch notes. Intentional removals are possible.',
    'missing_arma': 'Trace the winning armor reference to its source master and confirm that the armor addon exists.',
    'missing_model': 'Check the exact winning model path in loose files, mounted archives and existing generated output.',
    'base_model_reference': 'This path already appears on the same base-game addon. Check the asset before attributing it to an override.',
    'missing_script': 'Check the script name and the archive or loose PEX supplied for this profile.',
    'nonstandard_pex_size': 'Check compiler output. Offline parsing does not qualify this file for live use.',
    'behavior_output_shadowed': 'Compare the named behavior winner and intended generated output. Freshness is unknown.',
    'listed_archive_missing': 'Check the effective language and archive settings against the selected game Data folder.',
}


def advice(code):
    return ADVICE.get(code, 'Verify the indicated input and repeat the saved-profile inspection before drawing conclusions.')


def projection(index, profile):
    files, root = {}, {}
    for row in index.project(profile):
        name = row['path'].casefold()
        if row['namespace'] == 'Root':
            root[name] = row['providers']
        elif name.endswith(('.nif', '.pex', '.hkx', '.bsa', '.esp', '.esm', '.esl', '.dll', '_distr.ini')):
            files[name] = row['providers']
    return files, root


def plugins_for_profile(active, index, profile, files, read, emit):
    projected, inactive, copies = {}, [], 0
    for entry in index.plugin_sources(profile):
        key = entry['plugin'].casefold()
        if entry.get('priority') is not None:
            if key not in files or files[key][0]['path'] != entry['path']:
                copies += 1
                continue
            projected[key] = entry
        else:
            inactive.append(entry)
    plugins = {}
    for key, row in active.items():
        if key not in projected:
            emit('error', 'active_file_missing', row['plugin'])
            continue
        entry = projected[key]
        plugin = read('plugin', entry, lambda blob: records.parse(blob, entry['plugin']))
        if not plugin:
            continue
        plugins[key] = plugin
        if plugin.bad_ids:
            emit('error', 'light_formid_overflow', plugin.name, count=len(plugin.bad_ids),
                 examples=[f'{code:08X}' for code in plugin.bad_ids[:4]], provider=entry['name'])
        for reason, ids in plugin.gaps.items():
            emit('gap', 'record_unknown', plugin.name, reason=reason, count=len(ids),
                 examples=[f'{code:08X}' for code in ids[:3]])
    # An inactive provider is never a fallback for an active but missing master.
    disabled = [p for key, p in projected.items() if key not in active] + inactive
    for entry in disabled:
        plugin = read('inventory', entry, lambda blob: records.parse(blob, entry['plugin'], content=False))
        if plugin and plugin.bad_ids:
            emit('review', 'inactive_light_formid_overflow', plugin.name, count=len(plugin.bad_ids),
                 provider=entry['name'], layer=entry['enabled'])
    return plugins, len(projected), len(inactive), copies


def resources(profile, saved, active, files, read, emit, documents):
    game = Path(saved['paths']['game'])
    folder = Path(saved['paths']['profiles']) / profile
    vr = saved['game'] == 'Skyrim VR'
    try:
        listed = archives.configured_archives(game, folder, vr, documents)
        hints = {name.strip() for name in documents.lines(folder / 'archives.txt')}
    except (ValueError, OSError) as exc:
        emit('gap', 'archive_config', profile, reason=str(exc))
        listed, hints = set(), set()
    if not listed:
        emit('gap', 'base_archives_unconfirmed', profile)
    available, loaded = set(files), {}
    for key in sorted(listed - files.keys()):
        emit('review', 'listed_archive_missing', key)
    for key, providers in files.items():
        if '/' in key or not key.endswith('.bsa'):
            continue
        source = archives.source(key, listed, active, vr=vr, hints=hints)
        if not source:
            continue
        result = read('archive', providers[0], archives.resources)
        if result is not None:
            loaded[key] = source
            available.update(result)
    return available, loaded


def review(profile, index, saved, cache, documents):
    findings = []

    def emit(level, rule, subject, **details):
        findings.append(dict(level=level, rule=rule, subject=subject, **details))

    def read(kind, entry, decode):
        key = kind, entry['path'], entry['size'], entry['modifiedNs']
        if key not in cache:
            try:
                with records.mapped(entry) as view:
                    cache[key] = decode(view)
            except (ValueError, OSError, IndexError, OverflowError) as exc:
                cache[key] = exc
        value = cache[key]
        if isinstance(value, Exception):
            emit('review' if kind == 'inventory' else 'gap', 'unreadable_' + kind,
                 Path(entry['path']).name, provider=entry['name'], reason=str(value))
            return None
        return value

    name = profile['profile']
    vr = saved['game'] == 'Skyrim VR'
    active = rules.order(profile, emit, vr=vr)
    files, root = projection(index, name)
    for required in sorted(rules.primaries(vr) - files.keys()):
        if required not in active:
            emit('error', 'primary_file_missing', required)
    plugins, selected, disabled, shadowed = plugins_for_profile(active, index, name, files, read, emit)
    edges = rules.masters(active, plugins, emit)
    available, bsa = resources(name, saved, active, files, read, emit, documents)
    scripts, kinds = rules.content(plugins, available, emit, vr=vr)
    pegs = sum(f'scripts/{s}.pex' in files for s in scripts)
    parsed = unusual = 0
    for script in sorted(scripts):
        path = f'scripts/{script}.pex'
        if path in files:
            entry = files[path][0]
            if entry['size'] > 16 * 1024 * 1024:
                emit('gap', 'oversized_script', path)
            else:
                layout = read('pex', entry, lambda blob: records.pex_layout(blob, script))
                if layout is not None:
                    parsed += 1
                    if layout != 'standard':
                        unusual += 1
                        emit('review', 'nonstandard_pex_size', path, layout=layout, provider=entry['name'])

    dlls, distributions = 0, []
    for path, providers in files.items():
        entry = providers[0]
        if path.startswith('skse/plugins/') and path.endswith('.dll') and path.count('/') == 2:
            dlls += 1
            for plugin in read('diagnostics', entry, rules.diagnostics) or ():
                if plugin not in active:
                    emit('risk', 'disabled_dll_companion', path, plugin=plugin, provider=entry['name'])
        elif path.endswith('_distr.ini'):
            if entry['size'] > 8 * 1024 * 1024:
                emit('gap', 'oversized_distribution', path)
                continue
            assignments = read('distribution', entry, lambda b: list(rules.distributions(b))) or ()
            distributions.append((path, assignments))
    rules.distribution_issues(distributions, active, plugins, emit)
    generated = rules.generators(files, index.layers(name), emit)
    counts = Counter(item['level'] for item in findings)
    findings.sort(key=lambda item: (('error', 'gap', 'risk', 'review').index(item['level']),
                                    item['rule'], item['subject'].casefold()))
    return dict(profile=name, observed=dict(active=len(active), states=profile['pluginCounts'],
                parsed=len(plugins), masters=edges, projected=selected, inactiveLayers=disabled,
                shadowed=shadowed, rootCandidates=len(root), archiveIndexes=len(bsa),
                archiveCandidates=dict(sorted(bsa.items())), records=dict(kinds),
                scriptBindings=len(scripts), loosePex=pegs, parsedPex=parsed,
                nonstandardPex=unusual, dlls=dlls, spid=len(distributions)),
                counts=dict(counts), findings=findings, generators=generated)


def inspect(instance, profiles=None):
    import saved_profiles
    import profile_layers
    saved = saved_profiles.export(instance, profiles=profiles)
    if saved['game'] not in ('Skyrim Special Edition', 'Skyrim VR'):
        raise ValueError('Only Skyrim SE and Skyrim VR profiles are supported')
    index = profile_layers.build(saved)
    cache = {}
    documents = archives.Configuration()
    reports = [review(profile, index, saved, cache, documents) for profile in saved['profiles']]
    index.recheck()
    documents.recheck()
    complete = (bool(reports) and saved['complete'] and index.complete
                and not any(row['counts'].get('gap') for row in reports))
    codes = {finding['rule'] for row in reports for finding in row['findings']}
    return dict(schema='skyrim-autotest/compatibility/1', game=saved['game'],
                recommendations={code: advice(code) for code in sorted(codes)},
                source='saved', liveVerified=False, readComplete=complete,
                projectionIssues=index.issues, profiles=reports)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', type=Path, required=True)
    parser.add_argument('--bridge', type=Path, required=True, help='MO2 API Bridge development/tools')
    parser.add_argument('--autotest', type=Path, default=HERE.parents[1] / 'common/src/main')
    parser.add_argument('--profile', action='append')
    parser.add_argument('--json', action='store_true', help='Full findings on stdout')
    args = parser.parse_args()
    sys.path.extend([str(args.autotest.resolve()), str(args.bridge.resolve())])
    try:
        report = inspect(args.instance, args.profile)
    except (OSError, ValueError, ImportError, RuntimeError) as error:
        print(json.dumps(dict(readComplete=False, error=str(error)), ensure_ascii=False))
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(report['game'], '· saved profile projection · live state unverified')
        for row in report['profiles']:
            print(row['profile'], row['observed']['active'], 'active,',
                  row['observed']['masters'], 'master links,', row['counts'])
            groups = {}
            for finding in row['findings']:
                groups.setdefault((finding['level'], finding['rule']), []).append(finding)
            for (level, rule), group in groups.items():
                sample = max(group, key=lambda item: item.get('count', 1))
                detail = next((sample[k] for k in ('master', 'plugin', 'reason', 'count')
                               if k in sample and sample[k] != sample['subject']), '')
                if 'script' in sample:
                    key = ('subject', 'record', 'script')
                    impacted = sum(item['count'] for item in group
                                   if all(item[k] == sample[k] for k in key))
                    detail = f"{sample['script']} · {impacted} {sample['record']}"
                print(f"  {level} {rule} ({len(group)})", sample['subject'], detail)
                print('   ', report['recommendations'][rule])
            if groups:
                print('  See --json for individual findings and their evidence.')
        if not report['readComplete']:
            print('Incomplete read. Inspect the listed gaps and projection issues.')
    if not report['readComplete']:
        return 2
    return int(any(p['counts'].get('error') for p in report['profiles']))


if __name__ == '__main__':
    raise SystemExit(main())
