"""All compatibility test data is generated in memory. No installed files or game process."""
import contextlib
import io
import json
from pathlib import Path
from struct import pack
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zlib

TOOLS = Path(__file__).resolve().parents[4] / 'tools'
sys.path.insert(0, str(TOOLS))
from compatibility import archives, check, generation, records, rules
from skyrim_autotest.pex import declarations


def field(name, data):
    return pack('<4sH', name, len(data)) + data


def record(name, form, data, flags=0):
    return pack('<4sIII8x', name, len(data), flags, form) + data


def header(*masters, light=False):
    info = field(b'HEDR', pack('<fII', 1.7, 1, 0x800))
    for master in masters:
        info += field(b'MAST', master + b'\0')
    return record(b'TES4', 0, info, 0x200 if light else 0)


def pex(*, little=False, body=None):
    head = bytes.fromhex('fa57c0de03020001') + bytes(14)
    head += pack('>HH4sH', 2, 4, b'Test', 0)
    head += pack('>BHHH', 0, 0, 1, 0)  # debug, flags, objects, name
    payload = pack('>H14x', 1) if body is None else body
    return head + (pack('<I', len(payload)) if little else pack('>I', len(payload) + 4)) + payload


def bsa():
    folder, name = b'Meshes\0', b'test.NIF\0'
    header = pack('<4s8I', b'BSA\0', 105, 36, 3, 1, 1, len(folder), len(name), 0)
    directory = pack('<QIIQ', 1, 1, 0, 60 + len(name))
    return (header + directory + bytes([len(folder)]) + folder
            + pack('<QII', 1, 2, 84 + len(name)) + name + b'xx')


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.findings = []

    def emit(self, level, code, subject, **details):
        self.findings.append(dict(level=level, rule=code, subject=subject, **details))

    def codes(self):
        return [f['rule'] for f in self.findings]

    def test_inferred_primaries_do_not_need_stars(self):
        profile = {'profile': 'p', 'complete': True,
                   'plugins': [dict(plugin=n, state='implicit', loadOrderLine=i)
                               for i, n in enumerate(sorted(rules.primaries()), 1)]}
        self.assertEqual(len(rules.order(profile, self.emit)), 5)
        self.assertEqual(self.codes(), [])
        rules.order(profile, self.emit, vr=True)
        self.assertEqual(self.findings[-1]['files'], ['skyrimvr.esm'])

    def test_vr_explicit_unstarred_primaries_stay_unknown_until_the_lists_are_corrected(self):
        names = ['Skyrim.esm', 'Update.esm', 'Dawnguard.esm', 'HearthFires.esm',
                 'Dragonborn.esm', 'SkyrimVR.esm']
        rows = [dict(plugin=n, state='unknown', marker='', loadOrderLine=i, pluginsLine=i + 1)
                for i, n in enumerate(names, 2)]
        mod = dict(plugin='Test.esp', state='starred', marker='*', loadOrderLine=8, pluginsLine=9)
        profile = dict(profile='test', complete=True, plugins=rows + [mod])
        active = rules.order(profile, self.emit, vr=True)
        self.assertEqual(list(active), ['test.esp'])
        parsed = {'test.esp': records.parse(header(b'SkyrimVR.esm'), 'Test.esp')}
        rules.masters(active, parsed, self.emit, plugin_rows=profile['plugins'])
        self.assertEqual(self.codes(), ['unknown_state', 'missing_primary_order', 'unknown_master_state'])
        self.assertTrue(all(item['level'] == 'gap' for item in self.findings))
        self.assertEqual(self.findings[0]['files'], names)
        self.assertEqual(self.findings[0]['unstarredPrimaries'], [
            dict(plugin=n, loadOrderLine=i, pluginsLine=i + 1) for i, n in enumerate(names, 2)])

        self.findings.clear()
        profile['plugins'] = [dict(plugin=n, state='implicit', marker=None,
                                   loadOrderLine=i, pluginsLine=None)
                              for i, n in enumerate(names, 2)] + [dict(mod, pluginsLine=3)]
        active = rules.order(profile, self.emit, vr=True)
        self.assertEqual(list(active), [n.casefold() for n in names] + ['test.esp'])
        parsed.update({n.casefold(): records.parse(header(), n) for n in names})
        self.assertEqual(rules.masters(active, parsed, self.emit, plugin_rows=profile['plugins']), 1)
        self.assertEqual(self.findings, [])

    def test_primary_line_evidence_requires_both_lists_and_the_matching_edition(self):
        rows = [dict(plugin='SkyrimVR.esm', state='unknown', marker='', pluginsLine=4, loadOrderLine=7),
                dict(plugin='ThirdParty.esm', state='unknown', marker='', pluginsLine=5, loadOrderLine=8),
                dict(plugin='Skyrim.esm', state='unknown', marker='', pluginsLine=1),
                dict(plugin='Update.esm', state='unknown', loadOrderLine=2),
                dict(plugin='Dragonborn.esm', state='unknown', marker='*', pluginsLine=3, loadOrderLine=5)]
        for vr in (True, False):
            self.findings.clear()
            self.assertEqual(rules.order(dict(profile='test', complete=True, plugins=rows),
                                         self.emit, vr=vr), {})
            issue = next(item for item in self.findings if item['rule'] == 'unknown_state')
            self.assertEqual(len(issue['files']), len(rows))
            self.assertEqual(issue.get('unstarredPrimaries', []),
                             [dict(plugin='SkyrimVR.esm', pluginsLine=4, loadOrderLine=7)] if vr else [])

    def test_starred_plugins_require_winners_in_the_selected_profile(self):
        active = {name.casefold(): dict(plugin=name, state='starred')
                  for name in ('Base.esp', 'Fixture.esp')}
        inactive = [dict(plugin='Base.esp', name=layer, enabled=enabled, priority=None,
                         path=f'{layer}/Base.esp')
                    for layer, enabled in [('disabled', False), ('unlisted', None)]]
        index = Mock()
        index.plugin_sources.return_value = inactive

        def read(kind, entry, parse):
            self.assertEqual(kind, 'plugin' if entry['enabled'] else 'inventory')
            return parse(header(b'Skyrim.esm'))

        plugins, *_ = check.plugins_for_profile(active, index, 'test', {}, read, self.emit)
        self.assertEqual(plugins, {})
        self.assertEqual(self.findings, [
            dict(level='error', rule='active_file_missing', subject=row['plugin'])
            for row in active.values()])

        self.findings.clear()
        files = {key: [dict(plugin=row['plugin'], name='fixture', enabled=True, priority=1,
                            path=f'fixture/{key}')] for key, row in active.items()}
        index.plugin_sources.return_value = inactive + [chain[0] for chain in files.values()]
        plugins, *_ = check.plugins_for_profile(active, index, 'test', files, read, self.emit)
        self.assertEqual({k: p.masters for k, p in plugins.items()},
                         {k: ('skyrim.esm',) for k in active})
        self.assertEqual(self.findings, [])

    def test_complete_documents_do_not_prove_a_usable_order(self):
        profile = {'profile': 'p', 'complete': True, 'plugins': [
            dict(plugin='b.esp', state='starred', loadOrderLine=2, pluginsLine=1),
            dict(plugin='a.esp', state='starred', loadOrderLine=1, pluginsLine=2),
            dict(plugin='c.esl', state='starred', pluginsLine=3),
            dict(plugin='d.esp', state='unknown')]}
        rules.order(profile, self.emit)
        self.assertEqual(set(self.codes()), {'missing_primary_order', 'order_disagreement',
                                           'unknown_state', 'missing_load_order'})

    def test_masters_are_not_satisfied_by_later_or_disabled_files(self):
        mod = records.parse(header(b'Late.esm', b'Absent.esm'), 'mod.esp')
        active = {'mod.esp': {'loadOrderLine': 1}, 'late.esm': {'loadOrderLine': 2}}
        count = rules.masters(active, {'mod.esp': mod, 'late.esm': records.parse(header(), 'Late.esm')}, self.emit)
        self.assertEqual(count, 2)
        self.assertEqual(self.codes(), ['late_master', 'inactive_master'])

    def test_unknown_master_keeps_each_dependency_unverified(self):
        rows = [dict(plugin='Base.esm', state='unknown'), dict(plugin='Off.esm', state='unstarred')]
        mods = {'a.esp': records.parse(header(b'BASE.esm', b'Off.esm', b'Gone.esm'), 'A.esp'),
                'b.esp': records.parse(header(b'base.esm'), 'B.esp')}
        self.assertEqual(rules.masters({'a.esp': {}, 'b.esp': {}}, mods, self.emit, plugin_rows=rows), 4)
        self.assertEqual([(f['level'], f['rule'], f['master']) for f in self.findings], [
            ('gap', 'unknown_master_state', 'base.esm'),
            ('error', 'inactive_master', 'off.esm'),
            ('error', 'inactive_master', 'gone.esm'),
            ('gap', 'unknown_master_state', 'base.esm')])

    def test_light_checks_only_local_ids_even_when_scanning_an_inactive_copy(self):
        data = header(b'Master.esm', light=True)
        for fid in (0xFAFE, 0x1000FFF, 0x1001000):
            data += record(b'XYZW', fid, b'')
        self.assertEqual(records.parse(data, 'A.esp', content=False).bad_ids, [0x1001000])

    def test_bad_group_and_compressed_data_remain_uncertain(self):
        with self.assertRaises(ValueError):
            records.parse(header() + pack('<4sI16x', b'GRUP', 20), 'bad.esp')
        data = pack('<I', 20) + zlib.compress(b'short')
        mod = records.parse(header() + record(b'ACTI', 0x800, data, 0x40000), 'A.esp')
        self.assertTrue(mod.gaps)
        self.assertIsNone(mod.entries['a.esp', 0x800].attachments)

    def test_vmads_for_lost_restored_and_deleted_scripts(self):
        vmad = field(b'VMAD', pack('<HHHH4sBH', 5, 2, 1, 4, b'Test', 0, 0))
        mod = records.parse(header() + record(b'ACTI', 0x800, vmad), 'A.esp')
        for flags, replacement, lost in [(0, b'', True), (0x20, b'', False), (0, vmad, False)]:
            self.findings.clear()
            override = records.parse(header(b'A.esp') + record(b'ACTI', 0x800, replacement, flags), 'B.esp')
            rules.content({'a.esp': mod, 'b.esp': override}, {'scripts/test.pex'}, self.emit)
            self.assertEqual('script_override' in self.codes(), lost)

    def test_inherited_model_gap_is_not_attributed_to_the_last_mod(self):
        aa = record(b'ARMA', 0x802, field(b'MOD2', b'Armor\\missing.nif\0'))
        armor = record(b'ARMO', 0x801, field(b'MODL', pack('<I', 0x802)))
        master = records.parse(header() + aa + armor, 'Skyrim.esm')
        for replacement, code in ((aa, 'base_model_reference'),
                                  (aa.replace(b'missing', b'changed'), 'missing_model'),
                                  (record(b'ARMA', 0x802, b'', 0x20), 'missing_arma')):
            self.findings.clear()
            override = records.parse(header(b'Skyrim.esm') + replacement, 'Patch.esp')
            rules.content({'skyrim.esm': master, 'patch.esp': override}, set(), self.emit)
            self.assertEqual(self.codes(), [code])

    def test_spid_filters_comments_and_optional_targets(self):
        data = (b'; Item=0x1~Comment.esp\nItem=0x10~A.esp|0x1~Filter.esp|-0x7~Negative.esp\n'
                b'Item=0x11~A.ESP;0x9~Comment.esp\nSpell = -0x29~Excluded.esp\n')
        rows = list(rules.distributions(data))
        self.assertEqual(rows, [(2, 'a.esp', 16), (3, 'a.esp', 17)])
        rules.distribution_issues([('test', rows)], {}, {}, self.emit)
        self.assertEqual(self.codes(), ['distribution_inactive'])
        self.assertEqual((self.findings[0]['level'], self.findings[0]['count']), ('review', 2))

    def test_dll_filename_is_not_a_required_companion(self):
        self.assertEqual(rules.diagnostics(b'optional.esp\0PDB'), [])
        self.assertEqual(rules.diagnostics(b'[CRITICAL] A.esp is not enabled!\0'), ['a.esp'])

    def test_archive_whitelist_is_not_all_of_archives_txt(self):
        key = 'skyrim_vr - main.bsa'
        options = dict(vr=True, hints={key, 'disabled.bsa'})
        self.assertEqual(archives.source(key, set(), {'skyrimvr.esm'}, **options), 'vr_primary_and_archives_txt')
        self.assertFalse(archives.enabled(key, set(), set(), **options))
        self.assertFalse(archives.enabled('disabled.bsa', set(), {'skyrimvr.esm'}, **options))
        self.assertTrue(archives.enabled('test - textures.bsa', set(), {'test.esp'}))
        self.assertTrue(archives.enabled('base.bsa', {'base.bsa'}, set()))

    def test_archive_resource_bounds(self):
        self.assertEqual(archives.resources(bsa()), {'meshes/test.nif'})
        for invalid in (bsa()[:-1], bsa()[:50], bsa().replace(b'test.NIF\0', b'test.NIF!')):
            with self.assertRaises(ValueError):
                archives.resources(invalid)

    def test_recheck_covers_edited_deleted_or_previously_absent_ini(self):
        for before, after in [(None, b'new'), (b'old', None), (b'old', b'new')]:
            doc = archives.Configuration()
            with patch.object(doc, '_read', side_effect=(before, after)):
                doc.lines(Path('example.ini'))
                with self.assertRaisesRegex(ValueError, 'changed'):
                    doc.recheck()

    def test_offline_pex_size_anomaly_never_changes_the_game_parser(self):
        self.assertEqual(records.pex_layout(pex(), 'test'), 'standard')
        data = pex(little=True)
        with self.assertRaisesRegex(ValueError, 'object size'):
            declarations(data, 'test')
        self.assertEqual(records.pex_layout(data, 'test'), 'little_endian_payload_only')
        with self.assertRaisesRegex(ValueError, 'object size'):
            declarations(data, 'test')
        for malformed in (pex(little=True, body=bytes(3)), data + b'x', data[:-1]):
            with self.assertRaises(ValueError):
                records.pex_layout(malformed, 'test')

    def test_no_clean_status_for_incomplete_report(self):
        report = dict(game='test', profiles=[], recommendations={}, readComplete=False)
        args = ['check.py', '--instance', '.', '--bridge', '.', '--json']
        with patch.object(sys, 'argv', args), patch.object(check, '_use_package'), \
                patch.object(check, 'inspect', return_value=report) as inspect, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(check.main(), 2)
        inspect.assert_called_once()
        self.assertEqual(json.loads(out.getvalue()), report)

    def test_compact_report_locates_unstarred_master_in_both_documents_without_clearing_gap(self):
        finding = dict(level='gap', rule='unknown_state', subject='test', files=['SkyrimVR.esm'],
                       unstarredPrimaries=[dict(plugin='SkyrimVR.esm', pluginsLine=4, loadOrderLine=7)])
        profile = dict(profile='test', observed=dict(active=1, masters=0, vmad={}), counts={'gap': 1},
                       generators=dict(behaviorFiles=0), findings=[finding])
        report = dict(game='Skyrim VR', profiles=[profile], readComplete=False, projectionIssues=[],
                      recommendations={'unknown_state': check.advice('unknown_state')})
        args = ['check.py', '--instance', '.', '--bridge', '.']
        with patch.object(sys, 'argv', args), patch.object(check, '_use_package'), \
                patch.object(check, 'inspect', return_value=report), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(check.main(), 2)
        self.assertIn('plugins.txt / loadorder.txt lines) SkyrimVR.esm 4/7', output.getvalue())
        self.assertIn('MO2 core settings', output.getvalue())

    def test_package_only_saved_projection_and_generator_inputs(self):
        profile = dict(profile='Example')
        saved = dict(game='Skyrim VR', profiles=[profile], complete=True)
        index = Mock(issues=[], complete=True)
        index.layers.return_value = ()
        bridge = SimpleNamespace(saved_profiles=Mock(), profile_layers=Mock(), generator_inputs=Mock())
        bridge.saved_profiles.export.return_value = saved
        bridge.profile_layers.build.return_value = index
        bridge.generator_inputs.inspect.return_value = dict(
            schema='mo2-bridge/generators/1', profile='Example', complete=True, findings=[], issues=[],
            behaviors=dict(game=[]), bodyslide=dict(projects=[], outputs={}), pg={}, settings={},
            documents=[], layers=[], pluginBindings=[], pandora={})
        assets, emit = Mock(), Mock()
        modules = {'mo2aibridge_research': bridge, 'mo2aibridge_research.observe': None,
                   'saved_profiles': None, 'profile_layers': None, 'generator_inputs': None}
        with patch.dict(sys.modules, modules), \
                patch.object(check, 'review', return_value=dict(counts={}, findings=[])):
            report = check.inspect(Path('example'), ['Example'])
            summary, _ = generation.collect(index, profile, {}, assets, emit, {})
        bridge.saved_profiles.export.assert_called_once_with(Path('example'), profiles=['Example'])
        bridge.profile_layers.build.assert_called_once_with(saved)
        index.recheck.assert_called_once_with()
        bridge.generator_inputs.inspect.assert_called_once_with(index, profile, archive_lookup=assets.archive_lookup)
        emit.assert_not_called()
        self.assertEqual(summary['schema'], 'mo2-bridge/generators/1')
        self.assertTrue(report['readComplete'])
        self.assertFalse(report['liveVerified'])

    def test_incomplete_bridge_cannot_use_unrelated_generator_module(self):
        index, emit, unrelated = Mock(), Mock(), Mock()
        index.layers.return_value = ()
        with patch.dict(sys.modules, mo2aibridge_research=SimpleNamespace(), generator_inputs=unrelated):
            summary, _ = generation.collect(index, dict(profile='Example'), {}, Mock(), emit, {})
        unrelated.inspect.assert_not_called()
        self.assertEqual(emit.call_args.args, ('gap', 'generator_read', 'Example'))
        self.assertEqual(summary['freshness'], 'unverified')

    def test_standalone_subset_is_not_the_full_compatibility_reader(self):
        args = ['check.py', '--instance', '.', '--bridge', '.', '--autotest', 'subset', '--json']
        with patch.object(sys, 'argv', args), patch.object(check, '_use_package'), \
                patch.object(check, 'inspect') as inspect, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(check.main(), 2)
        inspect.assert_not_called()
        self.assertIn('pex.py', json.loads(out.getvalue())['error'])

    def test_wrong_bridge_directory_cannot_fall_back_to_cached_package(self):
        args = ['check.py', '--instance', '.', '--bridge', str(TOOLS), '--json']
        original = sys.path[:]
        with patch.dict(sys.modules, mo2aibridge_research=Mock()), patch.object(sys, 'argv', args), \
                patch.object(check, 'inspect') as inspect, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(check.main(), 2)
        inspect.assert_not_called()
        result = json.loads(out.getvalue())
        self.assertFalse(result['readComplete'])
        self.assertIn('mo2aibridge_research', result['error'])
        self.assertIn('plugins/mo2aibridge/research', result['error'])
        self.assertEqual(sys.path, original)

    def test_help_identifies_the_installed_research_addon(self):
        with patch.object(sys, 'argv', ['check.py', '--help']), contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as result:
                check.main()
        self.assertEqual(result.exception.code, 0)
        self.assertIn('plugins/mo2aibridge/research', out.getvalue())
        self.assertNotIn('Bridge development/src', out.getvalue())

    def test_incomplete_projection_shows_paths_once_and_preserves_json_and_exit(self):
        issues = [dict(reason='redirected', path=f'mods/model{i}') for i in range(8)]
        report = dict(game='Skyrim VR', profiles=[], recommendations={}, readComplete=False, projectionIssues=issues)
        args = ['check.py', '--instance', '.', '--bridge', 'plugins/mo2aibridge/research']
        with patch.object(check, '_use_package'), patch.object(check, 'inspect', return_value=report):
            with patch.object(sys, 'argv', args), contextlib.redirect_stdout(io.StringIO()) as short:
                self.assertEqual(check.main(), 2)
            with patch.object(sys, 'argv', args + ['--json']), contextlib.redirect_stdout(io.StringIO()) as full:
                self.assertEqual(check.main(), 2)
        self.assertEqual(short.getvalue().count('redirected mods/model0'), 1)
        self.assertNotIn('mods/model7', short.getvalue())
        self.assertIn('projectionIssues', short.getvalue())
        self.assertEqual(json.loads(full.getvalue())['projectionIssues'], issues)

    def test_imported_package_from_other_checkout_is_rejected(self):
        foreign = SimpleNamespace(__file__='other/mo2aibridge_research/__init__.py')
        with patch.dict(sys.modules, mo2aibridge_research=foreign), patch.object(sys, 'path', sys.path[:]), \
                patch.object(Path, 'is_file', return_value=True):
            with self.assertRaisesRegex(ValueError, 'another directory'):
                check._use_package('--bridge', Path('selected'), 'mo2aibridge_research')
