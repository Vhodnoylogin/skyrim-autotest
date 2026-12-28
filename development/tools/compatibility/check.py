"""Read-only saved-profile compatibility analysis for MO2 SE and VR."""
import sys

sys.dont_write_bytecode = True

import argparse
from collections import Counter
from importlib import import_module
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from compatibility import archives, configuration, generation, interfaces, links, meshes, packages, records, rules
from compatibility.assets import Assets


RESEARCH_DIR = 'plugins/mo2aibridge/research'


ADVICE = {
    **generation.ADVICE,
    'sound_patch_master_order': 'Compare the shared sound records against the patch master sequence. A different order can be intentional.',
    'npc_override': 'Review each race, voice and template change in winning order. Confirm inherited traits in the game.',
    'armor_model_history': 'Compare the per-plugin model history with the base armor addon and its final resources.',
    'base_script_unresolved': 'This was found on a base master. Verify the original game archives before attributing it to a mod.',
    'missing_fragment_script': 'Check the compiled fragment class and source quest or dialogue information record.',
    'missing_alias_script': 'Check the alias script in its source quest and the package supplying its PEX.',
    'fragment_entry_missing': 'Check the entry name against the installed script and archive order. Vanilla records can also differ.',
    'missing_pex_ancestor': 'Confirm that all parent classes are available. Unresolved inheritance limits the declaration check.',
    'vmad_extension_unknown': 'Inspect the extension in a plugin editor. Only the decoded direct bindings were evaluated.',
    'vmad_value_change': 'Compare the two normalized property values and any later overrides before considering a patch.',
    'invalid_vmad_index': 'Check the raw property FormID against the local master table. Do not reinterpret it in the global load order.',
    'ambiguous_player_reference': 'Verify PlayerRef in game. The plugin has no masters or local record for raw 00000014, which might denote the engine player.',
    'missing_vmad_target': 'Trace this property to the owning master and check for deletion or a missing form.',
    'undeclared_property': 'Check that the winning compiled script and the attaching plugin were built for the same schema.',
    'property_type_mismatch': 'Compare property types, including scalar versus array, in both VMAD and the winning PEX.',
    'pex_parent_unresolved': 'Locate the missing parent PEX. Check whether this class belongs to an optional feature.',
    'pex_call_unresolved': 'Review the static class call and its condition. The referenced feature may be optional.',
    'pex_method_unresolved': 'Compare compiled static calls with the functions declared by the chosen provider.',
    'native_script_version': 'Check the paired native and script packages, then confirm the specific declaration against the expected API.',
    'parallel_edition_library': 'Verify edition selection by the loader before drawing conclusions from sibling DLL files.',
    'native_script_overlay': 'Confirm that the native provider intentionally replaces the listed scripts from the other layer.',
    'installer_read_limit': 'Check the linked metadata or archive format before relying on the installation inventory.',
    'installer_member_evidence': 'Confirm the installer option against its contents. A CRC match alone does not establish the installation history.',
    'installer_not_linked': 'Use the exact archive basename from the active provider metadata.',
    'required_install_file_unresolved': 'Verify the required installer paths against the selected layer and the intended core installation.',
    'resource_read_limit': 'Check the named asset and format. Exclude this unreadable source from absence claims.',
    'archive_list_difference': 'Compare the saved archive hints with edition, INI and active plugin candidates. Verify mounts in a separate live test.',
    'other_model_reference': 'Verify the precise mesh path for this form. A different weight variant is not a substitute.',
    'invalid_texture_slot': 'Inspect this zero-based NIF texture slot. Use a safe Data-relative path. Other valid slots remain checked.',
    'invalid_texture_block': 'Check the block index and texture set layout in the NIF. No references were inferred from this damaged block.',
    'missing_texture': 'Check the named texture slot and supplying mesh. Separate referenced meshes from inventory-only candidates.',
    'oar_extension_unresolved': 'Verify the extension ID and condition branches against installed providers before enabling anything.',
    'oar_secondary_dependency': 'Verify that the condition extension has a working equipment display provider.',
    'oar_variant_missing': 'Check the resolved variant filename and project in the effective animation settings.',
    'xml_not_well_formed': 'Inspect the reported XML line and determine whether the engine reads that configuration.',
    'translation_encoding': 'Review text encoding for the active translation before changing localized strings.',
    'season_settings_differ': 'Compare active calendar settings with the intended season and cache setup.',
    'preset_distribution_shadowed': 'Check which preset distribution should win and whether a merged configuration is needed.',
    'wind_target_unresolved': 'Confirm the target plugin and local form used by this wind setting.',
    'distribution_missing_target': 'Check whether the assigned target FormID still exists in the specified active plugin.',
    'active_file_missing': 'Find the exact plugin in enabled layers and check its winning file before changing load order.',
    'primary_file_missing': 'Verify the game Data folder and the installed base masters for this edition.',
    'missing_primary_order': 'Check both saved lists and implicit base masters. Missing order evidence does not prove file loss.',
    'unknown_state': 'Compare both saved lists. For unstarred primary masters, verify MO2 core settings, '
                     'order and file providers before changing the profile.',
    'inactive_master': 'Resolve the named dependency before loading the dependent plugin.',
    'unknown_master_state': 'Compare the saved plugins.txt and loadorder.txt to establish whether this master is active.',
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
        elif name.endswith(('.nif', '.pex', '.hkx', '.bsa', '.esp', '.esm', '.esl', '.dll', '.ini', '.xml', '.json', '.dds', '.tri', '.swf', '.wav', '.xwm')):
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


def resources(profile, saved, active, files, read, emit, documents, assets):
    game = Path(saved['paths']['game'])
    folder = Path(saved['paths']['profiles']) / profile
    vr = saved['game'] == 'Skyrim VR'
    try:
        ordered = archives.primary_order(game, folder, vr, documents)
        listed = set(ordered)
        hints = {name.strip() for name in documents.lines(folder / 'archives.txt')}
    except (ValueError, OSError) as exc:
        emit('gap', 'archive_config', profile, reason=str(exc))
        ordered, listed, hints = [], set(), set()
    if not listed:
        emit('gap', 'base_archives_unconfirmed', profile)
    loaded = {}
    for key in sorted(listed - files.keys()):
        emit('review', 'listed_archive_missing', key)
    for key in archives.inferred_order(ordered, files, active, vr=vr, hints=hints):
        providers = files[key]
        source = archives.source(key, listed, active, vr=vr, hints=hints)
        if not source:
            continue
        result = read('archive', providers[0], archives.index)
        if result is not None:
            loaded[key] = source
            assets.add(key, result)
    unlisted = sorted(loaded.keys() - hints)
    if unlisted and hints:
        emit('review', 'archive_list_difference', profile, count=len(unlisted),
             archives=unlisted, extra=sorted(hints - loaded.keys()))
    return loaded


def review(profile, index, saved, cache, documents, seven=None, installers=()):
    files, root = projection(index, profile['profile'])
    with Assets(files, cache) as assets:
        return analyze(profile, index, saved, cache, documents, files, root, assets, seven, installers)


def analyze(profile, index, saved, cache, documents, files, root, assets, seven, installers):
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
                cache[key] = exc.with_traceback(None)
        value = cache[key]
        if isinstance(value, Exception):
            emit('review' if kind == 'inventory' else 'gap', 'unreadable_' + kind,
                 Path(entry['path']).name, provider=entry['name'], reason=str(value))
            return None
        return value

    name = profile['profile']
    vr = saved['game'] == 'Skyrim VR'
    active = rules.order(profile, emit, vr=vr)
    for required in sorted(rules.primaries(vr) - files.keys()):
        if required not in active:
            emit('error', 'primary_file_missing', required)
    plugins, selected, disabled, shadowed = plugins_for_profile(active, index, name, files, read, emit)
    edges = rules.masters(active, plugins, emit, plugin_rows=profile['plugins'])
    bsa = resources(name, saved, active, files, read, emit, documents, assets)
    model_refs = {}
    scripts, kinds = rules.content(plugins, assets, emit, vr=vr, model_refs=model_refs)
    forms = links.Forms(plugins)
    bindings, classes = links.audit(plugins, forms, assets, emit, vr=vr)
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
    rules.distribution_issues(distributions, active, plugins, emit, forms)
    providers, installer_stats = packages.inspect(index, name, assets, emit, seven, installers)
    libraries = interfaces.inspect(assets, bsa, classes, providers, read, emit, vr=vr)
    mesh_stats = meshes.inspect(assets, bsa, emit, model_refs)
    configs = configuration.inspect(assets, active, forms, read, emit)
    generated, body = generation.collect(index, profile, files, assets, emit, providers)
    generation.alternatives(index, name, findings, body)
    coverage = assets.report(emit)
    counts = Counter(item['level'] for item in findings)
    findings.sort(key=lambda item: (('error', 'gap', 'risk', 'review').index(item['level']),
                                    item['rule'], item['subject'].casefold()))
    return dict(profile=name, observed=dict(active=len(active), states=profile['pluginCounts'],
                parsed=len(plugins), masters=edges, projected=selected, inactiveLayers=disabled,
                shadowed=shadowed, rootCandidates=len(root), archiveIndexes=len(bsa),
                archiveCandidates=dict(sorted(bsa.items())), inferredArchiveOrder=list(bsa), records=dict(kinds), resources=coverage, vmad=bindings, configurations=configs, meshes=mesh_stats,
                scriptInterfaces=libraries, installers=installer_stats,
                scriptBindings=len(scripts), loosePex=pegs, parsedPex=parsed,
                nonstandardPex=unusual, dlls=dlls, spid=len(distributions)),
                counts=dict(counts), findings=findings, generators=generated)


def inspect(instance, profiles=None, *, seven=None, installers=()):
    from mo2aibridge_research import profile_layers, saved_profiles
    if bool(seven) != bool(installers):
        raise ValueError('Use --seven-zip and one or more --package names together')
    if seven and (not seven.is_absolute() or seven.name.lower() not in ('7z.exe', '7zz.exe', '7zz', '7z')
                  or str(seven).startswith('\\\\') or not seven.is_file() or seven.resolve() != seven):
        raise ValueError('Supply the absolute local path to your trusted 7-Zip executable')
    if any(Path(p).name != p or not p.lower().endswith('.7z') or ':' in p for p in installers):
        raise ValueError('Expected a linked .7z package filename without folders')
    saved = saved_profiles.export(instance, profiles=profiles)
    if saved['game'] not in ('Skyrim Special Edition', 'Skyrim VR'):
        raise ValueError('Only Skyrim SE and Skyrim VR profiles are supported')
    index = profile_layers.build(saved)
    cache = {}
    documents = archives.Configuration()
    reports = [review(profile, index, saved, cache, documents, seven, installers) for profile in saved['profiles']]
    index.recheck()
    documents.recheck()
    complete = (bool(reports) and saved['complete'] and index.complete
                and not any(row['counts'].get('gap') for row in reports))
    codes = {finding['rule'] for row in reports for finding in row['findings']}
    return dict(schema='skyrim-autotest/compatibility/1', game=saved['game'],
                recommendations={code: advice(code) for code in sorted(codes)},
                source='saved', liveVerified=False, readComplete=complete,
                projectionIssues=index.issues, profiles=reports)


def _use_package(option, directory, name):
    root = directory.resolve()
    init = root / name / '__init__.py'
    if not init.is_file():
        hint = f'<MO2>/{RESEARCH_DIR}' if option == '--bridge' else 'development/common/src/main'
        raise ValueError(f'{option} must point to the directory containing {name}/__init__.py. Try {hint}.')
    sys.path.insert(0, str(root))
    # Repeated in-process calls must not silently use another checkout.
    package = import_module(name)
    if Path(getattr(package, '__file__', None) or '').resolve() != init.resolve():
        raise ValueError(f'{name} was already loaded from another directory. '
                         f'Start a fresh Python process to switch {option}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--instance', type=Path, required=True, help='MO2 directory containing ModOrganizer.ini')
    parser.add_argument('--bridge', type=Path, required=True,
                        help=f'Trusted installed Bridge Research directory <MO2>/{RESEARCH_DIR} '
                             '(parent of mo2aibridge_research)')
    parser.add_argument('--autotest', type=Path, default=HERE.parents[1] / 'common/src/main',
                        help='Optional full Autotest package parent with the PEX reader. '
                             'Defaults to development/common/src/main in the Autotest checkout.')
    parser.add_argument('--profile', action='append', help='Exact saved profile name, repeatable. Default is all.')
    parser.add_argument('--seven-zip', type=Path, help='Optional absolute path to a trusted 7-Zip executable')
    parser.add_argument('--package', action='append', default=[], help='Exact linked .7z filename to list, repeatable')
    parser.add_argument('--json', action='store_true', help='Full findings on stdout')
    args = parser.parse_args()
    previous_path = sys.path[:]
    try:
        _use_package('--autotest', args.autotest, 'skyrim_autotest')
        _use_package('--bridge', args.bridge, 'mo2aibridge_research')
        # The standalone Bridge distribution needs only a subset of Autotest.
        if not (args.autotest / 'skyrim_autotest/pex.py').is_file():
            raise ValueError('--autotest must contain the full skyrim_autotest package including pex.py')
        report = inspect(args.instance, args.profile, seven=args.seven_zip, installers=args.package)
    except (OSError, ValueError, ImportError, RuntimeError) as error:
        print(json.dumps(dict(readComplete=False, error=str(error)), ensure_ascii=False))
        return 2
    finally:
        sys.path[:] = previous_path
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(report['game'], '· saved profile projection · live state unverified')
        issues = report['projectionIssues']
        if issues:
            print('Bridge projection issues', len(issues))
            for issue in issues[:6]:
                print(' ', issue.get('reason', 'unreadable'), issue.get('path', ''))
            if len(issues) > 6:
                print('  See projectionIssues in --json for the full list.')
        for row in report['profiles']:
            print(row['profile'], row['observed']['active'], 'active,',
                  row['observed']['masters'], 'master links,', row['counts'])
            info, generators = row['observed'], row['generators']
            print('  Direct VMAD links without a PEX:', info['vmad'].get('missingDirect', 0),
                  'mod,', info['vmad'].get('missingDirectBase', 0), 'base.')
            print('  Behavior HKX:', generators['behaviorFiles'], 'actor,',
                  generators.get('otherBehaviorFiles', 0), 'other meshes,',
                  sum(generators.get('behaviors', {}).get('templates', {}).values()), 'tool templates.')
            for pg in generators.get('pg', {}).get('manifests', ()):
                print('  PG', pg['source'], 'inputs', pg['original'], 'outputs', pg['patched'])
            groups = {}
            for finding in row['findings']:
                groups.setdefault((finding['level'], finding['rule']), []).append(finding)
            for (level, rule), group in groups.items():
                sample = max(group, key=lambda item: item.get('count', 1))
                detail = next((sample[k] for k in ('master', 'plugin', 'reason', 'count')
                               if k in sample and sample[k] != sample['subject']), '')
                if rule == 'unknown_state' and sample.get('unstarredPrimaries'):
                    detail = 'Unstarred primaries (plugins.txt / loadorder.txt lines) ' + ', '.join(
                        f"{item['plugin']} {item['pluginsLine']}/{item['loadOrderLine']}"
                        for item in sample['unstarredPrimaries'])
                if rule in ('script_override', 'base_script_change'):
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
