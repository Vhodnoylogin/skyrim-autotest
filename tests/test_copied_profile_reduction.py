from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from skyrim_autotest.copied_profile import apply, preview


SOURCE = {
    'modlist.txt': b'\xef\xbb\xbf# Mods\r\n*DLC: Dragonborn\r\n*Creation Club: ccbgssse001-fish\r\n'
                   b'+Alternate Start\r\n+Unselected\r\n+SkyUI\r\n-Folders_separator\r\n',
    'plugins.txt': b'# Plugins\r\n*Alternate.esp\r\n*Unselected.esp\r\n*SkyUI_SE.esp\r\nDormant.esp\r\n',
    'loadorder.txt': b'# Order\r\nSkyrim.esm\r\nDragonborn.esm\r\nccBGSSSE001-Fish.esm\r\nAlternate.esp\r\n'
                     b'Unselected.esp\r\nSkyUI_SE.esp\r\nDormant.esp\r\n',
}
POLICY = {'enabledMods': ['SkyUI', 'Alternate Start'],
          'enabledPlugins': ['SkyUI_SE.esp', 'Alternate.esp', 'Dragonborn.esm', 'Skyrim.esm'],
          'reason': 'Exact qualification composition'}
REDUCED = {
    'modlist.txt': SOURCE['modlist.txt'].replace(b'+Unselected', b'-Unselected'),
    'plugins.txt': b'# Plugins\r\n*Alternate.esp\r\n*SkyUI_SE.esp\r\n',
    'loadorder.txt': b'# Order\r\nSkyrim.esm\r\nDragonborn.esm\r\nAlternate.esp\r\nSkyUI_SE.esp\r\n',
}


def hashes(documents):
    return {name: sha256(document).hexdigest() for name, document in documents.items()}


class CopiedProfileReductionTests(unittest.TestCase):
    def test_preview_preserves_exact_selection_in_source_order_and_hashes_outputs(self):
        self.assertEqual(preview(SOURCE, POLICY), {
            'sourceHashes': hashes(SOURCE), 'projectedHashes': hashes(REDUCED),
            'enabledMods': ['Alternate Start', 'SkyUI'],
            'enabledPlugins': ['Skyrim.esm', 'Dragonborn.esm', 'Alternate.esp', 'SkyUI_SE.esp'],
        })

    def test_selected_plugins_require_observed_activation_and_load_order(self):
        for plugin, message in (('Dormant.esp', 'plugins.txt'), ('Absent.esp', 'loadorder.txt'),
                                ('ccBGSSSE001-Fish.esm', 'plugins.txt')):
            with self.subTest(plugin=plugin), self.assertRaisesRegex(ValueError, message):
                preview(SOURCE, {**POLICY, 'enabledPlugins': [plugin]})

        no_load_order = {**SOURCE, 'loadorder.txt': SOURCE['loadorder.txt'].replace(b'SkyUI_SE.esp\r\n', b'')}
        with self.assertRaisesRegex(ValueError, 'loadorder.txt: SkyUI_SE.esp'):
            preview(no_load_order, POLICY)

        explicitly_disabled = {**SOURCE, 'plugins.txt': SOURCE['plugins.txt'] + b'Skyrim.esm\r\n'}
        with self.assertRaisesRegex(ValueError, 'plugins.txt: Skyrim.esm'):
            preview(explicitly_disabled, POLICY)

    def test_preview_refuses_missing_documents_non_bytes_and_inactive_mods(self):
        with self.assertRaisesRegex(ValueError, 'exactly three'):
            preview({'modlist.txt': SOURCE['modlist.txt']}, POLICY)
        with self.assertRaisesRegex(ValueError, 'exactly three'):
            preview({**SOURCE, 'plugins.txt': bytearray(SOURCE['plugins.txt'])}, POLICY)
        with self.assertRaisesRegex(ValueError, 'explicit policy'):
            preview(SOURCE, None)
        with self.assertRaisesRegex(ValueError, 'mods are missing or disabled: Not Enabled'):
            preview(SOURCE, {**POLICY, 'enabledMods': ['Not Enabled']})

    def test_owned_apply_rejects_invalid_selection_without_writing_then_matches_preview(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source, target = root / 'Source', root / 'Autotest-proof'
            for folder in (source, target):
                folder.mkdir()
                for name, raw in SOURCE.items():
                    (folder / name).write_bytes(raw)
            session = SimpleNamespace(state={'id': 'proof', 'testProfileName': target.name,
                                             'testProfile': str(target), 'preflight': {'profile': source.name}},
                                      save=Mock(), log=Mock())
            configuration = {'game_edition': 'se', 'profiles': str(root),
                             'copied_profile_mods': {**POLICY, 'enabledPlugins': ['Dormant.esp']}}
            with self.assertRaisesRegex(ValueError, 'plugins.txt: Dormant.esp'):
                apply(session, configuration)
            self.assertEqual({name: (target / name).read_bytes() for name in SOURCE}, SOURCE)
            session.save.assert_not_called()
            session.log.assert_not_called()

            record = apply(session, {**configuration, 'copied_profile_mods': POLICY})
            self.assertEqual(record['status'], 'completed')
            self.assertEqual({name: (source / name).read_bytes() for name in SOURCE}, SOURCE)
            self.assertEqual({name: (target / name).read_bytes() for name in SOURCE}, REDUCED)
            self.assertEqual({Path(row['path']).name: row['afterSha256'] for row in record['files']},
                             preview(SOURCE, POLICY)['projectedHashes'])

    def test_owned_reduction_rejects_source_drift_even_if_a_copy_matches_the_drift(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source, target = root / 'Source', root / 'Autotest-proof'
            changed = {**SOURCE, 'loadorder.txt': SOURCE['loadorder.txt'].replace(
                b'Alternate.esp\r\nUnselected.esp\r\nSkyUI_SE.esp\r\n',
                b'SkyUI_SE.esp\r\nUnselected.esp\r\nAlternate.esp\r\n')}
            self.assertNotEqual(changed, SOURCE)
            for folder in (source, target):
                folder.mkdir()
                for name, raw in changed.items():
                    (folder / name).write_bytes(raw)
            session = SimpleNamespace(state={'id': 'proof', 'testProfileName': target.name,
                                             'testProfile': str(target), 'preflight': {'profile': source.name}},
                                      save=Mock(), log=Mock())
            configuration = {'game_edition': 'se', 'profiles': str(root), 'copied_profile_mods': POLICY}
            with self.assertRaisesRegex(ValueError, 'differs from preflight before composition'):
                apply(session, configuration, source_order=SOURCE)
            self.assertEqual({name: (target / name).read_bytes() for name in SOURCE}, changed)
            session.save.assert_not_called()
