"""Package-boundary checks for the independently installable roles."""

import hashlib
import json
import re
from pathlib import Path
from tools.source_layout import DEV, MAIN, portable_doc, source as member
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import test_release_bundle as canonical
from skyrim_autotest import executor_sources
from skyrim_autotest.semantic_companion import canonical_hash as digest
from tools import release_components
from tools.release_bundle import verify_bundle


ROLE_FILES = {
    'se': 'skyrim_autotest/examples/se-full-cycle.scenario.json',
    'vr': 'skyrim_autotest/examples/vr-full-cycle.scenario.json',
    'semi-test': 'docs/interactive-agent.md',
}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


class NativeRecipeTests(unittest.TestCase):
    @unittest.skipUnless((DEV / 'tools/build/build_nexus.py').is_file(), 'Checkout packaging only')
    def test_queue_identity_is_pinned_before_either_package_is_written(self):
        from tools.build.build_nexus import _queue_archive, _queue_pin
        from dashboard.src.main.install import COMPATIBLE
        from skyrim_autotest.dashboard import QUEUE_VERSION
        import io
        pin = _queue_pin()
        self.assertEqual(pin['archive'], f'Skyrim-Launch-Queue-{QUEUE_VERSION}.zip')
        self.assertEqual(set(pin['compatibleVersions']), {*COMPATIBLE, QUEUE_VERSION})
        files = {'app/START-HERE.md': b'original'}
        stream = io.BytesIO()
        release_components.write_archive(stream, files)
        raw = stream.getvalue()
        example = dict(pin, sha256=_sha(raw))
        self.assertEqual(_queue_archive(files, example), (pin['archive'], raw, _sha(raw)))
        for payload, metadata in (({'app/START-HERE.md': b'changed'}, example),
                                  (files, dict(example, archive='other.zip'))):
            with self.assertRaisesRegex(ValueError, 'pin mismatch'):
                _queue_archive(payload, metadata)

    @unittest.skipUnless((DEV / 'tools/build/build_nexus.py').is_file() and hasattr(Path, 'is_junction'),
                         'Queue installer needs Python 3.12+ and the checkout')
    def test_queue_compatibility_requires_the_whole_previous_application(self):
        from dashboard.src.main import install
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            launcher = root / 'Dashboard.cmd'
            launcher.write_bytes(b'prior')
            key = _sha(json.dumps({'Dashboard.cmd': _sha(b'prior')}, sort_keys=True).encode())
            with patch.dict(install.COMPATIBLE, {'prior': key}):
                install.verify(root, {}, compatible=True)
                with self.assertRaises(ValueError):
                    install.verify(root, {})
                (root / 'extra').write_bytes(b'')
                with self.assertRaises(ValueError):
                    install.verify(root, {}, compatible=True)
                (root / 'extra').unlink()
                launcher.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    install.verify(root, {}, compatible=True)

    def test_native_wait_recipe_matches_the_runtime_and_is_se_only(self):
        from skyrim_autotest import se_wait
        wait = json.loads(member('dependencies.json').read_bytes())['seGameWait']
        self.assertEqual((wait['runtime'], wait['file'], wait['sha256']),
                         (se_wait.RUNTIME, se_wait.DLL, se_wait.SHA256))
        for name in (wait['source'], wait['recipe'], 'native/wait/WaitScope.h',
                     'tests/native/se_wait_scope.cpp', 'docs/se-wait.md'):
            with self.subTest(name=name):
                self.assertTrue(member(name).is_file())
                self.assertEqual(release_components._role(name), 'se')

    def test_previous_boot_companion_is_vr_developer_only(self):
        for name in ('tools/recover_vr_reboot.py', 'tests/test_vr_boot_recovery.py'):
            with self.subTest(name=name):
                self.assertTrue(member(name).is_file())
                self.assertEqual(release_components._role(name), 'vr')
                self.assertNotIn(name, release_components.runtime_files('common', 'vr', 'se'))

    @unittest.skipUnless((DEV / 'tools/build/build_nexus.py').is_file(), 'Checkout packaging only')
    def test_nexus_installed_guides_are_navigable_offline(self):
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                self.check_installed_guides(edition)

    def check_installed_guides(self, edition):
        from tools.build.build_nexus import GUIDES, PREFIX, RUNTIME, core_files, runtime
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in RUNTIME | {'docs/se-wait.md'}:
                path = root/name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes((DEV/name).read_bytes() if name in GUIDES or name == 'docs/se-wait.md' else b'')
            for name in runtime(edition) | {'skyrim_autotest/AI_AGENTS.md'}:
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes((MAIN / name).read_bytes())
            (root / 'skyrim_autotest/debug.py').write_bytes(b'private test')
            (root / 'tools').mkdir(exist_ok=True)
            (root / 'tools/recover_vr_reboot.py').write_bytes(b'developer only')
            with (patch('tools.build.build_nexus._se_wait_files', return_value={}) as native,
                  patch('tools.build.build_nexus._vr_driver_files', return_value={}) as driver,
                  patch('tools.build.build_nexus._world_files', return_value={}) as world):
                (root/'dependencies.json').write_bytes(member('dependencies.json').read_bytes())
                data = core_files(root, edition, world_dir=root, vr_runtime=root)
                world.assert_called_once_with(root, edition)
                self.assertEqual(driver.call_count, int(edition == 'vr'))
                if edition == 'vr':
                    driver.assert_called_once_with(root)
                self.assertTrue(all(key.startswith(PREFIX) for key in data))
                self.assertNotIn(PREFIX+'skyrim_autotest/dashboard.py', data)
                bundle = root/'selected.zip'
                release_components.write_archive(bundle, data)
                self.assertEqual(native.call_count, int(edition == 'se'))
            with ZipFile(bundle) as archive:
                guides = list(GUIDES.values())
                if edition == 'se':
                    self.assertEqual(archive.read(PREFIX + 'se-wait.md'), (DEV/'docs/se-wait.md').read_bytes())
                    guides.append('se-wait.md')
                else:
                    self.assertNotIn(PREFIX + 'se-wait.md', archive.namelist())
                guide = archive.read(PREFIX + 'START-HERE.md')
                for marker in (b'GET /session', b'capabilities.research.modes', b'X-Token',
                               b'POST /research/start', b'{"mode":"compatibility"}',
                               b'GET /research/status', b'select=summary', b'summary.readComplete',
                               b'/profiles/0/findings', b'POST /research/cancel'):
                    self.assertIn(marker, guide)
                self.assertNotIn(b'research.cmd', guide.lower())
                self.assertNotIn(b'compatibility/check.py', guide)
                self.assertIn(b'--config <config.json> compatibility', guide)
                self.assertIn(PREFIX + 'skyrim_autotest/research.py', archive.namelist())
                self.assertFalse(any('compatibility' in Path(name).parts or 'test_profile_compatibility' in name
                                     for name in archive.namelist()))
                self.assertNotIn(PREFIX + 'skyrim_autotest/debug.py', archive.namelist())
                self.assertNotIn(PREFIX + 'tools/recover_vr_reboot.py', archive.namelist())
                for name in guides:
                    guide = archive.read(PREFIX+name).decode('utf-8')
                    for target in re.findall(r'\]\(([^)]+)\)', guide):
                        if '://' not in target and not target.startswith('#'):
                            self.assertIn(PREFIX+target.split('#')[0], archive.namelist(), name)

    @unittest.skipUnless((DEV / 'tools/build/build_nexus.py').is_file(), 'Checkout packaging only')
    def test_wait_helper_requires_its_release_pin(self):
        from tools.build.build_nexus import _se_wait_files
        from skyrim_autotest import se_wait
        with self.assertRaisesRegex(ValueError, 'se-wait-dir'):
            _se_wait_files(None)
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            with self.assertRaisesRegex(ValueError, 'Missing'):
                _se_wait_files(output)
            (output / se_wait.DLL).write_bytes(b'other build')
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                _se_wait_files(output)
            with patch.object(se_wait, 'SHA256', _sha(b'other build')):
                with self.assertRaisesRegex(ValueError, 'COPYING.txt'):
                    _se_wait_files(output)
                (output / 'COPYING.txt').write_text('incomplete')
                with self.assertRaisesRegex(ValueError, 'Unexpected'):
                    _se_wait_files(output)

    @unittest.skipUnless((DEV / 'tools/build/build_nexus.py').is_file(), 'Checkout packaging only')
    def test_nexus_roles_are_exhaustive_disjoint_and_exclude_unassigned_code(self):
        from tools.build.build_nexus import runtime
        inventory = release_components.runtime_files('common', 'se', 'vr', 'developer', 'semi-test')
        actual = {'skyrim_autotest/' + name for name in executor_sources.read(MAIN / 'skyrim_autotest')}
        self.assertEqual(inventory, actual)
        for role in ('se', 'vr'):
            names = runtime(role)
            self.assertNotIn('skyrim_autotest/voice_inbox.py', names)
            self.assertTrue(names.isdisjoint(release_components.runtime_files('developer')))
            for module in ('platform_mapping', 'save_archive', 'photo_archive', 'adapter_contract',
                           'tracking_basis', 'fixture_settings'):
                self.assertNotIn(f'skyrim_autotest/{module}.py', names)
            for module in ('save_custody', 'devbench_startup', 'dialogue', 'polygon', 'speech_broker'):
                self.assertIn(f'skyrim_autotest/{module}.py', names)
            self.assertIn('skyrim_autotest/runner.py', names)
            self.assertEqual('skyrim_autotest/vr_controller.py' in names, role == 'vr')
            self.assertEqual('skyrim_autotest/driver_sources.json' in names, role == 'vr')
            self.assertEqual('skyrim_autotest/se_gameplay.py' in names, role == 'se')
            self.assertEqual('skyrim_autotest/se_wait.py' in names, role == 'se')
        self.assertEqual(runtime('se') & runtime('vr'), release_components.runtime_files('common'))
        with self.assertRaisesRegex(ValueError, 'Unassigned'):
            release_components._role('skyrim_autotest/unreviewed.py')

    def test_portable_observer_recipe_supplies_all_target_sources(self):
        root = DEV
        project = (root / 'tools/native/owned_snapshot_example.xmake.lua').read_text(encoding='utf8')
        recipe = (root / 'docs/owned-snapshot-example.md').read_text(encoding='utf8')
        inputs = recipe.split('$files = @(', 1)[1].split(')', 1)[0]
        copied = set(re.findall(r"'([^']+)'", inputs))
        sources = set(re.findall(r'"((?:native|tests/native)/[^"]+\.cpp)"', project))
        self.assertIn('native/observation/VRSaveMappingObserver.cpp', sources)
        self.assertIn('tests/native/vr_save_mapping_observer.cpp', sources)
        self.assertFalse(sources - copied, sorted(sources - copied))
        for name in copied:
            with self.subTest(name=name):
                self.assertTrue(member(name).is_file())
                self.assertIn(release_components._role(name), {'common', 'vr'})


class ReleaseComponentsTests(unittest.TestCase):
    def setUp(self):
        fixture = canonical.ReleaseBundleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.distribution = fixture.path
        project = DEV
        wheel_docs = {}
        for source in (project / 'docs').glob('*.md'):
            name = source.relative_to(project).as_posix()
            contents = portable_doc(source.read_bytes())
            fixture.portable[name] = contents
            wheel_docs['skyrim_autotest/' + name] = contents.replace(
                b'(../skyrim_autotest/examples/', b'(../examples/')
        for directory, patterns in {
            'skyrim_autotest/examples': ('*.json',),
            'agent-kit': ('*.md', '*.json', '*.txt'),
            'integrations': ('*.js',),
        }.items():
            for pattern in patterns:
                for source in (MAIN / directory).glob(pattern):
                    fixture.portable[source.relative_to(MAIN).as_posix()] = source.read_bytes()
        self.source_files = fixture.portable
        self.release_pin = fixture.write(wheel_extra=wheel_docs)
        self.release = verify_bundle(self.distribution, self.release_pin)
        workspace = tempfile.TemporaryDirectory(prefix='autotest components ')
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.components = self.workspace / 'components'
        release_components.build(self.distribution, self.release_pin, self.components)
        self.manifest_path = self.components / 'components.json'
        raw = self.manifest_path.read_bytes()
        self.component_pin = _sha(raw)
        self.manifest = json.loads(raw)
        self.roles = self.manifest['components']

    def test_archives_match_role_manifests_and_canonical_sources(self):
        self.assertEqual(set(self.roles), {'common', *ROLE_FILES})
        self.assertEqual(self.manifest['canonicalManifestSha256'], self.release_pin)
        self.assertEqual(self.manifest['executorSourceSha256'], self.release['executorSourceSha256'])
        projected = {}
        for role, record in self.roles.items():
            with self.subTest(role=role):
                self.assertEqual(record['requiresAll'], [] if role == 'common' else ['common'])
                self.assertEqual(set(record['requiresOneOf']), {'se', 'vr'} if role == 'semi-test' else set())
                self.assertFalse(projected.keys() & record['files'].keys())
                projected.update(record['files'])
                artifact = record['artifact']
                path = self.components / artifact['name']
                raw = path.read_bytes()
                self.assertEqual(artifact['sha256'], _sha(raw))
                self.assertEqual(artifact['size'], len(raw))
                with ZipFile(path) as archive:
                    names = archive.namelist()
                    self.assertEqual(len(names), len(record['files']))
                    self.assertEqual({name: _sha(archive.read(name)) for name in names}, record['files'])
                for other, member in ROLE_FILES.items():
                    self.assertEqual(member in record['files'], role == other)
        self.assertEqual(projected, {name: _sha(raw) for name, raw in self.source_files.items()})

    def test_installs_only_selected_role_and_pins_the_delivered_executor(self):
        for role in ('vr', 'semi-test'):
            (self.components / self.roles[role]['artifact']['name']).unlink()
        target = self.workspace / 'selected se'
        receipt = release_components.install(self.components, self.component_pin, target, ('se',))
        self.assertEqual(Path(receipt['root']), target)
        self.assertEqual(tuple(receipt['roles']), ('se',))
        self.assertEqual(receipt['componentManifestSha256'], self.component_pin)
        self.assertEqual(receipt['executorSourceSha256'], self.release['executorSourceSha256'])
        self.assertIs(receipt['liveQualified'], False)
        marker = target / 'component-selection.json'
        self.assertEqual(json.loads(marker.read_bytes()), {
            'contract': 'skyrim-autotest-component-selection/1',
            'roles': ['se'],
            'componentManifestSha256': self.component_pin,
        })
        installed = executor_sources.catalogue(executor_sources.read(target / 'skyrim_autotest'))
        self.assertEqual(digest(installed), receipt['runtimeSourceSha256'])
        self.assertNotEqual(receipt['runtimeSourceSha256'], self.release['executorSourceSha256'])
        self.assertIn('se_gameplay.py', installed)
        self.assertNotIn('vr_controller.py', installed)
        self.assertNotIn('voice_listener.py', installed)
        member = ROLE_FILES['se']
        self.assertEqual((target / member).read_bytes(), self.source_files[member])
        self.assertFalse(any((target / ROLE_FILES[role]).exists() for role in ('vr', 'semi-test')))

    def test_one_edition_imports_without_unselected_sources_or_the_checkout(self):
        import subprocess
        import sys
        script = """
import importlib, pathlib, sys
root, edition = pathlib.Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(root))
from skyrim_autotest import component_selection, platform, provider_plan, editions, test_extension, command_bus_mcp
if component_selection.selected() != (edition,):
    raise AssertionError('wrong edition')
for module in (root / 'skyrim_autotest').glob('*.py'):
    if module.stem != '__main__':
        imported = importlib.import_module('skyrim_autotest.' + module.stem)
        if pathlib.Path(imported.__file__).resolve() != module.resolve():
            raise AssertionError('import outside the selected components')
configuration = {'game_edition': edition}
plan = {'cell': 'QASmoke', 'steps': [{'tool': 'platform', 'args': {'operation': 'state.read'}}]}
platform.validate(plan['steps'][0]['args'])
editions.validate_scenario(configuration, plan, *editions.input_route(configuration))
provider_plan.validate(configuration, plan, {})
test_extension.prepare(configuration, plan)
command_bus_mcp._property('action')
# The first menu-exit request must work with *only* the selected edition installed.
# Stop at the descriptor probe, before any game action.
from unittest.mock import Mock, patch
from skyrim_autotest import game_shutdown, menu_shutdown, transport
session = Mock(state={'configuration': dict(configuration, **{edition + '_shutdown': 'main-menu-v1'}),
                      'game': {'pid': 23, 'birth': 42, 'path': 'Skyrim' + edition.upper() + '.exe'}, 'port': 1})
with patch.object(game_shutdown, '_alive', return_value=True), patch.object(
        transport, 'request', side_effect=TimeoutError('descriptor probe')) as probe:
    assert not menu_shutdown.request_and_wait(session)
    assert session.state['gracefulGameExit']['error']['message'] == 'descriptor probe'
    assert probe.call_count == 1 and probe.call_args.args == (1, 'api/tools')
    session.tool.assert_not_called()
inactive = ({'operation': 'controller.perform', 'request': {'action': 'release_all'}}
            if edition == 'se' else {'operation': 'world.read', 'request': {'domain': 'se-gameplay', 'observation': 'snapshot'}})
try:
    platform.validate(inactive)
except ValueError:
    pass
else:
    raise AssertionError('foreign edition admitted')
"""
        for edition in ('se', 'vr'):
            target = self.workspace / ('only-' + edition)
            release_components.install(self.components, self.component_pin, target, (edition,))
            result = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(target), edition],
                                    capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))

    def test_installs_semi_test_with_one_edition_and_without_the_other_archive(self):
        (self.components / self.roles['se']['artifact']['name']).unlink()
        target = self.workspace / 'selected vr and semi test'
        receipt = release_components.install(self.components, self.component_pin, target, ('vr', 'semi-test'))
        self.assertEqual(set(receipt['roles']), {'vr', 'semi-test'})
        self.assertEqual(receipt['executorSourceSha256'], self.release['executorSourceSha256'])
        for role in receipt['roles']:
            member = ROLE_FILES[role]
            self.assertEqual((target / member).read_bytes(), self.source_files[member])
        self.assertFalse((target / ROLE_FILES['se']).exists())

    def test_refuses_incorrect_pins_and_invalid_roles_without_publishing(self):
        target = self.workspace / 'absent'
        wrong = '0' * 64
        with self.assertRaises(ValueError):
            release_components.build(self.distribution, wrong, target)
        self.assertFalse(target.exists())
        with self.assertRaises(ValueError):
            release_components.install(self.components, wrong, target, ('se',))
        self.assertFalse(target.exists())
        for roles in ((), ('common',), ('no-such-role',), ('se', 'se'), ('semi-test',)):
            with self.subTest(roles=roles):
                with self.assertRaises(ValueError):
                    release_components.install(self.components, self.component_pin, target, roles)
                self.assertFalse(target.exists())
        se = self.components / self.roles['se']['artifact']['name']
        raw = se.read_bytes()
        se.write_bytes(b'!' + raw[1:])
        with self.assertRaises(ValueError):
            release_components.install(self.components, self.component_pin, target, ('se',))
        self.assertFalse(target.exists())

    def test_refuses_occupied_destination_and_preserves_its_contents(self):
        target = self.workspace / 'existing'
        target.mkdir()
        kept = target / 'unrelated.txt'
        kept.write_bytes(b'Existing installation')
        with self.assertRaises((ValueError, FileExistsError)):
            release_components.install(self.components, self.component_pin, target, ('se',))
        self.assertEqual(list(target.iterdir()), [kept])
        self.assertEqual(kept.read_bytes(), b'Existing installation')

    def test_refuses_rehashed_archive_with_wrong_member_bytes(self):
        target = self.workspace / 'unpublished'
        artifact = self.roles['se']['artifact']
        path = self.components / artifact['name']
        with ZipFile(path) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        entries[ROLE_FILES['se']] += b'\n'
        with ZipFile(path, 'w', ZIP_DEFLATED) as archive:
            for name, raw in entries.items():
                archive.writestr(name, raw)
        raw = path.read_bytes()
        artifact.update(sha256=_sha(raw), size=len(raw))
        manifest = json.dumps(self.manifest).encode('utf-8')
        self.manifest_path.write_bytes(manifest)
        with self.assertRaisesRegex(ValueError, 'Component archive contents differ'):
            release_components.install(self.components, _sha(manifest), target, ('se',))
        self.assertFalse(target.exists())
