"""Account for all client-side installer choices without downloading native code."""
import hashlib
import io
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from tools.source_layout import DEV


@unittest.skipUnless((DEV / 'tools/build/nexus_fomod.py').is_file(), 'Checkout packaging only')
class Packages(unittest.TestCase):
    def setUp(self):
        from tools.build import nexus_fomod
        self.fomod = nexus_fomod

    def test_one_release_requires_both_matching_cores(self):
        from tools.build import build_nexus as build
        with tempfile.TemporaryDirectory() as tmp:
            def write(suffix, role, version=build.VERSION, digest='a'*64):
                with build.ZipFile(Path(tmp) / f'Skyrim-Autotest-{suffix}-{build.VERSION}.zip', 'w') as z:
                    z.writestr(build.PREFIX + build.FILENAME, json.dumps(
                        dict(roles=[role], componentManifestSha256=digest)))
                    z.writestr(build.PREFIX + 'skyrim_autotest/__init__.py', f'__version__ = "{version}"')
            write('SE-AE', 'se')
            with self.assertRaisesRegex(ValueError, 'Missing'):
                build.verify_core_pair(Path(tmp))
            for args in [('se',), ('vr', '0.0.0'), ('vr', build.VERSION, 'b'*64)]:
                write('VR', *args)
                with self.assertRaises(ValueError):
                    build.verify_core_pair(Path(tmp))
            write('VR', 'vr')
            build.verify_core_pair(Path(tmp))

    def expand(self, files, edition, observers=()):
        doc = ET.fromstring(files['fomod/ModuleConfig.xml'])
        chosen = list(doc.findall('./requiredInstallFiles/folder'))
        inputs = doc.findall('installSteps/installStep')
        editions = inputs[0].find('optionalFileGroups/group')
        self.assertEqual(editions.get('type'), 'SelectExactlyOne')
        game = editions.findall('./plugins/plugin')[edition]
        chosen.extend(game.findall('./files/folder'))
        if observers:
            flag = game.find('conditionFlags/flag')
            visible = [step for step in inputs[1:] if step.find('visible/flagDependency').attrib == {
                'flag': flag.get('name'), 'value': flag.text}]
            self.assertEqual(len(visible), 1)
            group = visible[0].find('optionalFileGroups/group')
            self.assertEqual(group.get('type'), 'SelectAtLeastOne')
            for index in observers:
                chosen.extend(group.findall('plugins/plugin')[index].findall('./files/folder'))
        result = {}
        for folder in chosen:
            self.assertEqual(folder.get('destination'), '')
            source = folder.get('source').replace('\\', '/') + '/'
            matches = {path[len(source):]: data for path, data in files.items() if path.startswith(source)}
            self.assertTrue(matches)
            self.assertFalse(matches.keys() & result.keys())
            result.update(matches)
        return result

    def test_core_prerequisites_follow_the_selected_runtime(self):
        from skyrim_autotest.dashboard import QUEUE_VERSION
        from tools.build import build_nexus as nexus
        original = (nexus.HERE / 'dependencies.json').read_bytes()
        common = {'python', 'mo2', 'mo2-api-bridge', 'devbench'}
        for edition, extra in [('se', {'skse64', 'address-library'}), ('vr', {'sksevr', 'vr-address-library'})]:
            with self.subTest(edition=edition):
                data = json.loads(nexus._edition_spec(original, edition))
                required = {row['id']: row['source'] for row in data['required']}
                self.assertEqual(set(required), common | extra)
                self.assertTrue(required['mo2-api-bridge'].endswith('/mods/194799'))
                provider = next(row for row in data['required'] if row['id'] == 'devbench')
                self.assertEqual(provider['versionMinimum'], '1.44.0')
                self.assertEqual(provider['nexusFileId'], 867999)
                self.assertIn('/mods/181326?file_id=867999&', provider['source'])
                self.assertFalse(any(key.startswith('historical') for key in provider))
                bridge = next(row for row in data['required'] if row['id'] == 'mo2-api-bridge')
                self.assertRegex(bridge['observedBuildSha256'], r'^[0-9a-f]{64}$')
                from skyrim_autotest import bridge_environment, bridge_save_receipts
                self.assertEqual(bridge['nativeEnvironment']['environment'], bridge_environment.SCHEMA)
                self.assertEqual(bridge['nativeEnvironment']['environmentScope'], bridge_environment.SCOPE)
                self.assertEqual(bridge['nativeOwnedSaves']['environmentOwnedSaves'], bridge_save_receipts.CONTRACT)
                self.assertRegex(bridge['nativeReferenceCommit'], r'^[0-9a-f]{40}$')
                self.assertRegex(bridge['legacyPython']['observedBuildSha256'], r'^[0-9a-f]{64}$')
                self.assertEqual(bridge['ownedCloseCapabilities'], {
                    'guardedMO2Close': True, 'downloadActivity': 'mo2-download-state/1'})
                self.assertEqual(data['launchQueue']['archive'], f'Skyrim-Launch-Queue-{QUEUE_VERSION}.zip')
                self.assertEqual('driver' in data, edition == 'vr')
                self.assertEqual('seGameWait' in data, edition == 'se')
                self.assertNotIn('store.steampowered.com', json.dumps(data))
                optional = {row['id'] for row in data['optional']}
                self.assertNotIn('world-observer', optional)
                self.assertNotIn('msvc', optional)
                if edition == 'vr':
                    from skyrim_autotest import vr_driver
                    driver = data['driver']
                    self.assertEqual(driver['distribution'], 'bundled')
                    self.assertEqual(driver['bundleSha256'], vr_driver.bundle_sha256())
                    self.assertEqual(driver['dllSha256'], vr_driver.BUILD['dllSha256'])
                    self.assertFalse(driver['stockArchiveRequired'])
                    self.assertNotIn('rebuildCommand', driver)
                    self.assertNotIn('archive', driver)

    def test_upstream_driver_acquisition_matches_the_runtime(self):
        from tools.build import build_nexus as nexus
        for field in ('archive', 'archiveSha256', 'upstreamDllSha256'):
            spec = json.loads((nexus.HERE / 'dependencies.json').read_bytes())
            spec['driver'][field] = 'wrong'
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'Driver source'):
                nexus._edition_spec(json.dumps(spec), 'vr')

    def test_vr_package_accepts_only_the_reviewed_binary_and_settings(self):
        from tools.build import build_nexus as nexus
        from skyrim_autotest import runner, vr_driver
        archive = io.BytesIO()
        settings = {name: name.encode() for name in vr_driver.RESOURCES}
        with nexus.ZipFile(archive, 'w') as stream:
            for name, raw in settings.items():
                stream.writestr('null/' + name, raw)
            stream.writestr('null/VALVE-OPENVR-LICENSE.txt', b'notice')
            stream.writestr('null/' + vr_driver.DLL, b'unapproved stock dll')
            stream.writestr('null/bin/win64/driver_null.pdb', b'debug data')
        sdk = json.loads((vr_driver.PACKAGE / 'driver_sources.json').read_bytes())
        with (tempfile.TemporaryDirectory() as tmp, patch.object(vr_driver, 'stock_archive',
                return_value=archive.getvalue()), patch.dict(vr_driver.RESOURCES,
                {name: hashlib.sha256(raw).hexdigest() for name, raw in settings.items()})):
            root = Path(tmp)
            binary = root / 'dependencies/driver-build/driver_null.dll'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'reviewed x64 adapter')
            receipt = dict(vr_driver.BUILD, dllSha256=runner.sha(binary), sourceFileHashes=sdk['files'],
                           source=vr_driver.SOURCE + '.git', sdkHeader=vr_driver.SDK_HEADER,
                           compilationSources=vr_driver.translation_units(sdk))
            path = binary.with_name('manifest.json')
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, 'Unexpected VR adapter'):
                nexus._vr_driver_files(root)
            with patch.dict(vr_driver.BUILD, dllSha256=runner.sha(binary)):
                notice = root / 'dependencies/driver-source-files/LICENSE.txt'
                notice.parent.mkdir()
                notice.write_bytes(b'wrong notice')
                with self.assertRaises(vr_driver.Blocked):
                    nexus._vr_driver_files(root)
                notice.write_bytes(b'BSD')
                sdk['files']['LICENSE.txt'] = runner.sha(notice)
                path.write_text(json.dumps(receipt))
                with patch.object(vr_driver, 'source_inputs', return_value=({}, sdk)):
                    files = nexus._vr_driver_files(root)
                directory = 'skyrim_autotest/' + vr_driver.DIRECTORY + '/'
                self.assertEqual(files, {directory + vr_driver.DLL: binary.read_bytes(),
                                         **{directory + name: raw for name, raw in settings.items()},
                                         'licenses/virtual-vr/Devkit-BSD-3-Clause.txt': b'BSD',
                                         'licenses/virtual-vr/Valve-OpenVR.txt': b'notice'})
                self.fomod.validate({nexus.PREFIX + k: raw for k, raw in files.items()})
                for name, raw in settings.items():
                    with self.assertRaises(ValueError):
                        self.fomod.validate({nexus.PREFIX + directory + name: raw + b'!'})
                    with self.assertRaises(ValueError):
                        self.fomod.validate({'other/' + name: raw})
                path.write_text(json.dumps(dict(receipt, sourceFileHashes={})))
                with self.assertRaisesRegex(ValueError, 'source catalogue'):
                    nexus._vr_driver_files(root)

    def test_world_reader_must_match_edition_and_has_no_passive_skse_entry(self):
        from tools.build import build_nexus as nexus
        from skyrim_autotest import world_state
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            for edition in ('se', 'vr'):
                path = base / edition / world_state.DLL
                path.parent.mkdir()
                path.write_bytes(edition.encode())
                with self.assertRaises(ValueError):
                    nexus._world_files(base, edition)
                pin = hashlib.sha256(path.read_bytes()).hexdigest()
                with patch.dict(world_state.BUILDS, {edition: (pin, 'schema', 'version')}):
                    payload = nexus._world_files(base, edition)
                    self.assertEqual(payload['skyrim_autotest/' + world_state.DLL], edition.encode())
                    self.assertIn('licenses/world/' + edition + '.txt', payload)
                    self.assertNotIn(world_state.DEST, payload)

    def test_installer_pins_match_the_physics_projects(self):
        for label, (version, _, se, vr) in self.fomod.OBSERVERS.items():
            with self.subTest(plugin=label):
                spec = json.loads((DEV/'plugins'/label.lower()/'plugin.json').read_bytes())
                self.assertEqual(spec['name'], 'Autotest' + label)
                self.assertEqual(spec['version'], version)
                self.assertEqual(set(spec['editions']), set(self.fomod.EDITIONS))
                self.assertNotEqual(se, vr)
                for digest in (se, vr):
                    self.assertRegex(digest, r'^[0-9a-f]{64}$')

    def test_all_thirty_physics_choices_match_individual_plugins(self):
        names = list(self.fomod.OBSERVERS)
        def package(_, name, edition):
            return {name + '.dll': name.encode(), name + '.' + edition + '.json': edition.encode(),
                    name + '/NOTICE': (edition if name == 'CBPC' else 'both').encode()}
        with patch.object(self.fomod, 'original', side_effect=package):
            files = self.fomod.physics(None, '1.0.0')
        self.assertEqual(sum(name.endswith('.dll') for name in files), 4)
        for size in range(1, 5):
            for chosen in itertools.combinations(range(4), size):
                for index, edition in enumerate(('se', 'vr')):
                    expected = {}
                    for i in chosen:
                        expected.update(package(None, names[i], edition))
                    self.assertEqual(self.expand(files, index, chosen), expected)

    def test_dashboard_is_a_separate_pinned_archive_with_no_interpreter(self):
        from tools.build import build_nexus as nexus
        files = nexus._queue_payload()
        self.assertIn('app/skyrim_autotest/dashboard.py', files)
        self.assertIn('app/skyrim_autotest/mo2_downloads.py', files)
        self.assertIn('install.py', files)
        _, raw, digest = nexus._queue_archive(files, nexus._queue_pin())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
        self.assertTrue(nexus._queue_pin()['optional'])

    def test_refuse_embedded_runtime_wrappers_nested_zips_and_ambiguous_paths(self):
        for name, raw in [('app/python.exe', b'x'), ('Install.CMD', b'x'), ('data/queue.zip', b''),
                          ('readme.md', b'PK\x03\x04'), ('Python/abc.py', b'x'), ('license.txt', b'MZ'),
                          ('a/../b.py', b'x'), ('a\\b', b'x'), ('LOWER.TXT', b'x')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.fomod.validate({name:raw, 'lower.txt':b'y'})
