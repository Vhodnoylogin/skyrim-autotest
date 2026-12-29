"""Account for all client-side installer choices without downloading native code."""
import hashlib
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
        from tools.build import build_nexus as nexus
        original = (nexus.HERE / 'dependencies.json').read_bytes()
        common = {'python', 'mo2', 'mo2-api-bridge', 'devbench'}
        for edition, extra in [('se', {'skse64', 'address-library'}), ('vr', {'sksevr', 'vr-address-library'})]:
            with self.subTest(edition=edition):
                data = json.loads(nexus._edition_spec(original, edition))
                required = {row['id']: row['source'] for row in data['required']}
                self.assertEqual(set(required), common | extra)
                self.assertTrue(required['mo2-api-bridge'].endswith('/mods/194799'))
                self.assertEqual('driver' in data, edition == 'vr')
                self.assertEqual('seGameWait' in data, edition == 'se')
                self.assertNotIn('store.steampowered.com', json.dumps(data))
                optional = {row['id'] for row in data['optional']}
                self.assertNotIn('world-observer', optional)
                self.assertEqual('msvc' in optional, edition == 'vr')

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
