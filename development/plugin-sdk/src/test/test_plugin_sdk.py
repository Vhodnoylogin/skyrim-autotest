"""Contract checks with non-executable PE header fixtures. No game, compiler or mod installation."""
from pathlib import Path
import json
import re
import struct
import subprocess
import sys
import tempfile
import unittest

SDK = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SDK))
import plugin


def image(path, spec=None):
    # Only the SDK's offline header/descriptor checks use this file. Never load it.
    buf = bytearray(128)
    buf[:2] = b'MZ'
    struct.pack_into('<I4sH', buf, 60, 64, b'PE\0\0', 0x8664)
    struct.pack_into('<HH', buf, 86, 0x2002, 0x20b)
    if spec:
        buf.extend(b'SKSEPlugin_Load\0SKSEPlugin_Version\0' + plugin.descriptor(spec).encode())
    path.write_bytes(buf)
    return path


class PluginTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.project = self.base / 'separate mod'
        self.spec_path = self.project / 'plugin.json'
        self.output = self.base / 'inputs'
        self.dll = self.base / 'ExampleProbe.dll'

    def scaffold(self, scope='actor'):
        plugin.create(self.project, 'example-mod.probe', 'ExampleProbe', scope)
        self.spec = plugin.load(self.spec_path)
        self.assertIn('AUTOTEST_PLUGIN(', (self.project / 'src/main/Plugin.cpp').read_text())
        image(self.dll, self.spec)

    def prepare(self, edition='se', **kwargs):
        plugin.prepare(self.project, self.dll, self.output, edition, **kwargs)
        config = plugin.load(self.output / 'config-fragment.json')
        scenario = plugin.load(self.output / 'scenario.json')
        manifest = plugin.load(self.output / 'manifest.json')
        plugin.scenarios.validate(scenario, config)
        self.assertTrue(plugin.test_extension.prepare(config, scenario)[0])
        self.assertEqual(config['test_extensions'][0]['sha256'], plugin.digest(self.output / 'manifest.json'))
        self.assertEqual(config['staged_plugins'][0]['sha256'], plugin.digest(self.dll))
        self.assertEqual(len(config['staged_plugins']), 1)
        return config, scenario, manifest['exports']['sample']

    def test_actor_in_both_editions_and_immutable_inputs(self):
        self.scaffold()
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                self.output = self.base / edition
                config, scenario, export = self.prepare(edition, target=0xFF000123)
                self.assertEqual(export['responseContract'], 'owned-snapshot-v2')
                self.assertEqual(export['inputs'], ['targetFormId'])
                self.assertEqual(export['resultTypes']['actor.form'], 'integer')
                self.assertEqual(scenario['steps'][0]['args']['request'], {'targetFormId': 0xFF000123})
                self.assertEqual('startMode' in scenario, edition == 'vr')
                with self.assertRaises(FileExistsError):
                    self.prepare(edition)
                config['staged_plugins'][0]['sha256'] = '1' * 64
                with self.assertRaisesRegex(ValueError, 'conflicts'):
                    plugin.test_extension.prepare(config, scenario)
                (self.output / 'manifest.json').write_text('{}')
                with self.assertRaisesRegex(ValueError, 'pin'):
                    plugin.test_extension.prepare(config, scenario)

    def test_world_has_no_implicit_player_target(self):
        self.scaffold('world')
        with self.assertRaisesRegex(ValueError, 'no --target'):
            self.prepare(target=20)
        self.assertFalse(self.output.exists())
        _, scenario, export = self.prepare('vr')
        self.assertEqual(export['inputs'], [])
        self.assertEqual(export['resultTypes'], {'playerCell': 'integer'})
        self.assertEqual(scenario['steps'][0]['args']['request'], {})
        self.assertNotIn('targetFormId', export['inputSchema']['properties'])

    def test_no_writes_for_invalid_project_or_target(self):
        with self.assertRaises(ValueError):
            plugin.create(self.project, 'Invalid.ID', 'Probe')
        self.assertFalse(self.project.exists())
        self.scaffold()
        with self.assertRaises(FileExistsError):
            plugin.create(self.project, 'example-mod.probe', 'ExampleProbe')
        for target in (0, -1, True, '0x14', 0x100000000, 20.0):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.prepare(target=target)
            self.assertFalse(self.output.exists())

    def test_stale_binary_does_not_adopt_new_results_or_editions(self):
        self.scaffold()
        for change in (dict(resultTypes={'position': 'string'}), dict(editions=['se']),
                       dict(version='1.0.1'), dict(requires=['stock.dll'])):
            plugin.save(self.spec_path, self.spec | change)
            with self.assertRaisesRegex(ValueError, 'current declaration'):
                self.prepare()
            self.assertFalse(self.output.exists())
        self.spec['editions'] = ['se']
        image(self.dll, self.spec)
        plugin.save(self.spec_path, self.spec)
        with self.assertRaisesRegex(ValueError, 'edition'):
            self.prepare('vr')
        self.assertFalse(self.output.exists())

    def test_required_module_is_pinned_without_installing_it(self):
        self.scaffold()
        self.spec['requires'] = ['stock.dll']
        plugin.save(self.spec_path, self.spec)
        image(self.dll, self.spec)
        dep = image(self.base / 'Stock.dll')
        other = image(self.base / 'Other.dll')
        for modules in ([], [self.dll], [dep, dep], [dep, other]):
            with self.assertRaises(ValueError):
                self.prepare(modules=modules)
            self.assertFalse(self.output.exists())
        _, _, export = self.prepare(modules=[dep])
        self.assertEqual(export['requiredModules'], [{'basename': 'stock.dll', 'sha256': plugin.digest(dep)}])

    def test_invalid_declarations_and_duplicate_keys(self):
        self.scaffold()
        for values in (dict(provider='world_observer'), dict(scope='anything'), dict(author=3),
                       dict(version='999.0.0'), dict(editions=['vr', 'vr']), dict(name='../file'),
                       dict(resultTypes={'actor.fake': 'integer'}), dict(resultTypes={'process': 'object'}),
                       dict(resultTypes={'x': 'undefined'}), dict(requires=['../file.dll']),
                       dict(name='CON'), dict(name='lpt2'), dict(requires=['com1.dll']),
                       dict(requires=['exampleprobe.dll']), dict(requires=['a.dll', 'a.dll']),
                       dict(path='untrusted.py')):
            with self.subTest(values=values), self.assertRaises(ValueError):
                plugin.header(self.spec | values)
        self.spec_path.write_text('{"id":"a","id":"b"}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            plugin.load(self.spec_path)

    def test_reject_non_images_or_unrelated_images(self):
        self.scaffold()
        for invalid in (b'', b'MZ' + plugin.descriptor(self.spec).encode(), image(self.dll).read_bytes()):
            self.dll.write_bytes(invalid)
            with self.assertRaises(ValueError):
                self.prepare()
            self.assertFalse(self.output.exists())

    def test_plain_state_read_has_no_mod_or_sdk_dependency(self):
        # Use a new interpreter so imports from other tests cannot mask a regression.
        source = """import sys
sys.path.insert(0, sys.argv[1])
from skyrim_autotest import platform
platform.validate({'operation': 'state.read'})
forbidden = {'plugin', 'skyrim_autotest.preset_domain', 'skyrim_autotest.morph_session',
             'skyrim_autotest.human_provider_config'}
loaded = sorted(forbidden.intersection(sys.modules))
if loaded:
    sys.exit(str(loaded))
"""
        subprocess.run([sys.executable, '-I', '-B', '-c', source, str(plugin.COMMON)],
                       cwd=self.base, check=True, timeout=30)

    def test_installed_mod(self):
        from zipfile import ZipFile
        from skyrim_autotest.installed_plugins import discover
        self.scaffold()
        self.prepare()
        archive = self.base/'plugin.zip'
        plugin.package(self.output, archive)
        cfg = dict(mods=str(self.base), game_edition='se')
        with ZipFile(archive) as zipfile:
            zipfile.extractall(self.base/'Probe')
        self.assertEqual(discover(cfg, []), [])
        self.assertNotIn('test_extensions', cfg)
        for _ in range(2):
            self.assertEqual(discover(cfg, ['Probe']), ['Probe'])
            self.assertEqual(len(cfg['test_extensions']), 1)
            self.assertEqual({p['path'] for p in cfg['vfs_pins']},
                             {'SKSE/Plugins/ExampleProbe.dll', f"SKSE/AutotestPlugins/{self.spec['id']}.se.json"})
        self.assertNotIn('staged_plugins', cfg)
        with self.assertRaises(ValueError):
            discover(dict(cfg, game_edition='vr'), ['Probe'])
        with self.assertRaises(ValueError):
            discover(cfg, ['Probe', 'Probe'])
        with self.assertRaises(ValueError):
            discover(dict(cfg, staged_plugins=[dict(destination='SKSE/Plugins/ExampleProbe.dll')]), ['Probe'])
        Path(cfg['vfs_pins'][0]['real']).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            discover(cfg, ['Probe'])

    def test_package_is_reproducible_exclusive_and_bound_to_the_stage(self):
        from zipfile import ZipFile
        self.scaffold()
        cfg, _, _ = self.prepare()
        first, second = self.base/'first.zip', self.base/'second.zip'
        plugin.package(self.output, first)
        plugin.package(self.output, second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        with ZipFile(first) as archive:
            self.assertTrue(all(info.date_time == (2026, 10, 4, 0, 0, 0) for info in archive.infolist()))
        with self.assertRaises(FileExistsError):
            plugin.package(self.output, first)
        stage, = cfg['staged_plugins']
        for change in (dict(sha256='a'*64), dict(destination='SKSE/Plugins/Other.dll')):
            plugin.save(self.output/'config-fragment.json', cfg | dict(staged_plugins=[stage | change]))
            refused = self.base/'refused.zip'
            with self.assertRaisesRegex(ValueError, 'Prepared files'):
                plugin.package(self.output, refused)
            self.assertFalse(refused.exists())

    def test_connection_uses_only_active_mods(self):
        from zipfile import ZipFile
        from skyrim_autotest import connection, profile_inputs, config
        from unittest.mock import patch
        self.scaffold()
        self.prepare()
        archive = self.base/'plugin.zip'
        plugin.package(self.output, archive)
        with ZipFile(archive) as bundle:
            bundle.extractall(self.base/'mods/Probe')
        for rel in ['mods/Tools/SKSE/Plugins/devbench.dll', 'plugins/mo2aibridge/__init__.py']:
            path = self.base/rel
            path.parent.mkdir(parents=True)
            path.touch()
        profile = self.base/'profiles/QA'
        profile.mkdir(parents=True)
        (self.base/'ModOrganizer.ini').write_text('[General]\ngamePath='+self.base.as_posix()+'\n')
        with patch.object(profile_inputs, 'launch_files'), patch.object(connection, '_documents', return_value=self.base):
            for enabled in [False, True, False]:
                lines = '+Tools\n' + ('+' if enabled else '-') + 'Probe\n'
                (profile/'modlist.txt').write_text(lines)
                value, _, _ = connection.discover(self.base, 'se', 'QA', None)
                self.assertEqual('Probe' in value['required_mods'], enabled)
                self.assertEqual(bool(value.get('test_extensions')), enabled)
                self.assertEqual(bool(value.get('vfs_pins')), enabled)
                self.assertFalse(value['staged_plugins'])
                if enabled:
                    profile_inputs.selected_mods(value, lines.encode())
                    with self.assertRaises(connection.Blocked):
                        profile_inputs.selected_mods(value, b'+Tools\n-Probe\n')

    def test_manual_config_binds_the_same_pins_for_check_and_run(self):
        from skyrim_autotest import config, launch_vfs
        from zipfile import ZipFile
        self.addCleanup(setattr, config.P, 'value', config.P.value)
        self.scaffold()
        _, scenario, _ = self.prepare()
        archive = self.base/'plugin.zip'
        plugin.package(self.output, archive)
        with ZipFile(archive) as bundle:
            bundle.extractall(self.base/'mods/Probe')
        path = self.base/'config.json'
        manual = config.template('se')
        manual.update(mods=str(self.base/'mods'), runtime=str(self.base/'runs'), required_mods=['Tools', 'Probe'])
        plugin.save(path, manual)
        checked = config.load(path)
        self.assertEqual(checked, config.P.snapshot())
        plan, _ = plugin.test_extension.prepare(config.P.snapshot(), scenario)
        self.assertEqual(plan['steps:0']['manifestSha256'], checked['test_extensions'][0]['sha256'])
        pins = launch_vfs.configured_plan(config.P.snapshot())
        self.assertEqual(len(pins), 2)
        metadata, = [p for p in pins if p['path'].endswith('.json')]
        self.assertEqual(metadata['sha256'], plan['steps:0']['manifestSha256'])
        winner, = [p for p in pins if p['path'].endswith('.dll')]
        self.assertEqual(winner['sha256'], plugin.digest(self.dll))
        Path(winner['real']).write_bytes(b'wrong')
        with self.assertRaises(config.ConfigurationError):
            config.load(path)
        self.assertEqual(checked, config.P.snapshot())
        plugin.save(path, manual | dict(required_mods=['Tools']))
        self.assertFalse(config.load(path).get('test_extensions'))
        self.assertFalse(launch_vfs.configured_plan(config.P.snapshot()))

    def test_installed_plugins_cannot_compete_for_a_provider(self):
        from skyrim_autotest.installed_plugins import discover
        self.scaffold()
        cfg = dict(mods=str(self.base), game_edition='se')
        for name in ('One', 'Two'):
            skse = self.base/name/'SKSE'
            (skse/'Plugins').mkdir(parents=True)
            (skse/'AutotestPlugins').mkdir()
            spec = self.spec | dict(id='example.'+name.lower(), name=name)
            dll = image(skse/'Plugins'/(name+'.dll'), spec)
            plugin.save(skse/'AutotestPlugins'/(spec['id']+'.se.json'), plugin.manifest(spec, plugin.digest(dll)))
        with self.assertRaisesRegex(ValueError, 'provider'):
            discover(cfg, ['One', 'Two'])
        self.assertNotIn('test_extensions', cfg)
        self.assertNotIn('vfs_pins', cfg)

    def test_optional_plugins_are_standalone(self):
        for kind in ('cbpc', 'fsmp', 'havok', 'geometry'):
            project = SDK.parent / 'plugins' / kind
            spec = plugin.load(project / 'plugin.json')
            self.assertIn('AUTOTEST_PLUGIN_VERSION', plugin.header(spec))
            self.assertTrue((project / 'src/test/test.cpp').is_file())
            self.assertTrue((project / 'src/main/Plugin.cpp').is_file())
            if kind in ('cbpc', 'fsmp'):
                with self.assertRaisesRegex(ValueError, '--module'):
                    plugin.manifest(spec, '0' * 64, [])

    def test_selectable_plugin_is_opt_in_and_closed(self):
        self.scaffold()
        schema = dict(type='object', properties={'item': dict(type='integer')}, additionalProperties=False)
        for change in (dict(selection=[]), dict(selection={'type': 'object'}),
                       dict(selection=schema, scope='world'), dict(selection=dict(schema, additionalProperties=True))):
            with self.assertRaises(ValueError):
                plugin.header(self.spec | change)
        plugin.save(self.spec_path, self.spec | dict(selection=schema))
        with self.assertRaisesRegex(ValueError, 'current declaration'):
            self.prepare()
        sample = plugin.manifest(self.spec, '1' * 64)['exports']['sample']
        with self.assertRaisesRegex(ValueError, 'undeclared'):
            plugin.inspect_extension.validate_request(sample, dict(targetFormId=20, selection={}), 'se', 20)

    def test_geometry_requests_in_both_editions(self):
        self.project = SDK.parent / 'plugins/geometry'
        spec = plugin.load(self.project/'plugin.json')
        self.dll = image(self.base/'AutotestGeometry.dll', spec)
        guide = (SDK.parent/'docs/geometry-plugin.md').read_text(encoding='utf-8')
        examples = [json.loads(text) for text in re.findall(r'```json\s*(.*?)```', guide, re.S)]
        self.assertEqual(len(examples), 2)
        for edition in ('se', 'vr'):
            self.output = self.base/edition
            cfg, scenario, export = self.prepare(edition)
            documented = dict(scenario, steps=examples)
            plugin.scenarios.validate(documented, cfg)
            self.assertEqual(len(plugin.test_extension.prepare(cfg, documented)[0]), 2)
            self.assertEqual(export['inputs'], ['targetFormId', 'selection'])
            request = scenario['steps'][0]['args']['request']
            query = dict(contains='Body', indices=list(range(128)), topology=True,
                         includeHavok=True, nodes=['Spine', 'Shoulder'])
            request['selection'] = query
            self.assertTrue(plugin.test_extension.prepare(cfg, scenario)[0])
            for change in (dict(indices=[True]), dict(indices=[-1]), dict(indices=[65535]),
                           dict(indices=list(range(129))), dict(nodes=['x']*33), dict(contains=''),
                           dict(unknown=True), dict(includeHavok=1), dict(perspective='wrong')):
                request['selection'] = query | change
                with self.assertRaisesRegex(ValueError, 'schema'):
                    plugin.test_extension.prepare(cfg, scenario)

if __name__ == '__main__':
    unittest.main()
