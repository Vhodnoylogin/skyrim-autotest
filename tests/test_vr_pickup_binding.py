import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import qualification_run, vr_pickup_binding as binding
from tools import prepare_vr_pickup_binding as recipe


ACTIVATE = b'Activate\t\t0x12\t\t0xff\t0x1000\t\t0xff\t0xff\t0x07\t0xff\t0x20\t0xff\t1\r\n'
COMBINED = b'Teleport Or Activate\t0xff\t0xff\t0xff\t0xff\t0x20\t0xff\r\n'
STOCK = b'// Main Gameplay\r\n' + ACTIVATE + COMBINED + b'\r\n// Menu Mode\r\nAccept\t!0,Activate\r\n'
EXPECTED = STOCK.replace(b'0x1000\t\t0xff', b'0x1000\t\t0x20')


def digest(content):
    return sha256(content).hexdigest()


class VRPickupBindingTests(unittest.TestCase):
    def test_pin_requires_exact_output_and_one_normalized_destination(self):
        entry = {'destination': r'iNtErFaCe\CoNtRoLs/pc\CONTROLmapVR.TXT',
                 'source': 'external/controlmapvr.txt', 'sha256': binding.SHA256}
        self.assertEqual(binding.require_fixture({'staged_plugins': [entry]}), entry)
        choices = [
            [],
            None,
            [dict(entry, sha256=binding.STOCK_SHA256)],
            [dict(entry, source='')],
            [entry, dict(entry, destination=binding.DESTINATION)],
            [dict(entry, destination='SKSE/Plugins/controlmapvr.txt')],
        ]
        for staged in choices:
            with self.subTest(staged=staged), self.assertRaisesRegex(ValueError, 'one exact staged'):
                binding.require_fixture({'staged_plugins': staged})

    def test_only_a_direct_observed_primary_mapping_matches(self):
        selected = {'role': 'right', 'primaryRole': 'right', 'event': 'Activate',
                    'device': 'vivePrimary', 'key': 32}
        self.assertTrue(binding.matches(selected))
        self.assertTrue(binding.matches(dict(selected, role='left', primaryRole='left')))
        for different in ({'role': 'left'}, {'primaryRole': 'left'}, {'event': 'Teleport Or Activate'},
                          {'device': 'viveSecondary'}, {'key': 33}, {'key': 32.0},
                          {'role': None, 'primaryRole': None}):
            with self.subTest(different=different):
                self.assertFalse(binding.matches(dict(selected, **different)))
        self.assertFalse(binding.matches(None))

    def test_recipe_keeps_every_other_byte_and_stages_only_inside_new_external_directory(self):
        with (TemporaryDirectory() as home,
              patch.object(recipe, 'STOCK_SHA256', digest(STOCK)),
              patch.object(recipe, 'SHA256', digest(EXPECTED))):
            root = Path(home)
            source = root / 'stock-controlmap.txt'
            source.write_bytes(STOCK)
            output = root / 'candidate'
            config = recipe.prepare(source, output)
            self.assertEqual(source.read_bytes(), STOCK)
            self.assertEqual((output / 'controlmapvr.txt').read_bytes(), EXPECTED)
            self.assertEqual(json.loads(config.read_bytes()), {'staged_plugins': [
                {'source': str(output.resolve() / 'controlmapvr.txt'),
                 'destination': binding.DESTINATION, 'sha256': digest(EXPECTED)},
            ]})
            with self.assertRaises(FileExistsError):
                recipe.prepare(source, output)

    def test_wrong_stock_duplicate_row_or_wrong_output_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'exact stock'):
            recipe.render(STOCK)
        duplicated = STOCK + ACTIVATE
        with (patch.object(recipe, 'STOCK_SHA256', digest(duplicated)),
              self.assertRaisesRegex(ValueError, 'one exact stock')):
            recipe.render(duplicated)
        with (patch.object(recipe, 'STOCK_SHA256', digest(STOCK)),
              self.assertRaisesRegex(ValueError, 'reviewed one-token change')):
            recipe.render(STOCK)

    def test_full_cycle_uses_current_packaged_case_and_preserves_save_custody(self):
        with (TemporaryDirectory() as home,
              patch.object(recipe, 'STOCK_SHA256', digest(STOCK)),
              patch.object(recipe, 'SHA256', digest(EXPECTED))):
            root = Path(home)
            source = root / 'stock-controlmap.txt'
            source.write_bytes(STOCK)
            output = root / 'candidate'
            recipe.prepare(source, output, full_cycle=True)
            scenario = json.loads((output / 'vr-full-cycle-direct.scenario.json').read_bytes())
        self.assertTrue(scenario['requireSaveCustody'])
        self.assertTrue(scenario['recordPickupInput'])
        self.assertEqual(scenario['pickupBindingMode'], 'direct-vive-primary')
        self.assertTrue(qualification_run.canonical_scenario('vr', scenario))
        scenario.pop('requireSaveCustody')
        self.assertFalse(qualification_run.canonical_scenario('vr', scenario))

    def test_recipe_refuses_a_checkout_before_reading_or_writing(self):
        with self.assertRaisesRegex(ValueError, 'outside Git'):
            recipe.prepare(Path('unused'), recipe.ROOT / 'output-forbidden')


if __name__ == '__main__':
    unittest.main()
