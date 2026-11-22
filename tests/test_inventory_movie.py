"""SE Inventory settings only admit the exact observed movie digest."""

from copy import deepcopy
import unittest

from skyrim_autotest import inventory_movie


DIGEST = '1a' * 32
RESOURCE = 'Interface/InventoryMenu.swf'
CELL = '0x00032AE7'


def sample(*, opened=True):
    return {
        'contract': 'devbench.inventory_menu', 'schemaVersion': 1,
        'phase': 'skse_ui_task', 'sampleId': 4,
        'inventory': {'open': opened},
        'assetIdentity': {
            'status': 'available', 'resourcePath': RESOURCE,
            'source': 'bethesda-resource-stream', 'sha256': DIGEST,
            'bytes': 70488, 'movieUrl': RESOURCE if opened else None,
        },
    }


def observed(sample_id, opened):
    raw = sample(opened=opened)
    raw.update(sampleId=sample_id, worldPaused=opened, worldCellFormId=CELL)
    raw['inventory']['inputBlocked'] = False
    return {'providerObservation': raw, 'menu': {
        'open': opened, 'worldPaused': opened, 'sampleId': sample_id,
        'worldCellFormId': CELL, 'inputBlocked': False,
        'assetIdentity': {'sampleId': sample_id, 'open': opened, **raw['assetIdentity']},
    }}


class InventoryMovieTests(unittest.TestCase):
    def test_policy_accepts_an_exact_lowercase_digest_only(self):
        inventory_movie.policy({'sha256': DIGEST})
        for malformed in ({}, {'sha256': DIGEST.upper()}, {'sha256': DIGEST[:-1]},
                          {'sha256': 'x' * 64}, {'sha256': True},
                          {'sha256': DIGEST, 'path': RESOURCE}, [DIGEST]):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                inventory_movie.policy(malformed)

    def test_exact_resource_for_open_and_closed_reads(self):
        for opened in (True, False):
            with self.subTest(opened=opened):
                observation = sample(opened=opened)
                before = deepcopy(observation)
                inventory_movie.validate(observation, DIGEST)
                self.assertEqual(observation, before)

    def test_inventory_contract_phase_and_strict_numeric_types(self):
        for changes in ({'contract': 'other'}, {'schemaVersion': True},
                        {'schemaVersion': 1.0}, {'schemaVersion': 2},
                        {'sampleId': False}, {'sampleId': 4.0}, {'sampleId': 0},
                        {'phase': 'skse_main_thread_task'}, {'phase': None},
                        {'inventory': {'open': 1}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                inventory_movie.validate({**sample(), **changes}, DIGEST)
        missing_phase = sample()
        del missing_phase['phase']
        with self.assertRaises(ValueError):
            inventory_movie.validate(missing_phase, DIGEST)

    def test_unavailable_substitution_or_wrong_digest_is_refused(self):
        for changes in ({'status': 'unavailable'}, {'source': 'loose-disk-path'},
                        {'resourcePath': 'Interface/FavoritesMenu.swf'},
                        {'sha256': 'b2' * 32}, {'sha256': DIGEST.upper()},
                        {'bytes': True}, {'bytes': 70488.0}, {'bytes': 0},
                        {'bytes': 2 ** 36}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                observation = sample()
                observation['assetIdentity'].update(changes)
                inventory_movie.validate(observation, DIGEST)
        without_identity = sample()
        del without_identity['assetIdentity']
        with self.assertRaises(ValueError):
            inventory_movie.validate(without_identity, DIGEST)

    def test_open_scaleform_url_must_identify_the_inventory_movie(self):
        for url in (RESOURCE, 'data/interface/inventorymenu.swf', r'DATA\Interface\InventoryMenu.SWF'):
            with self.subTest(url=url):
                observation = sample()
                observation['assetIdentity']['movieUrl'] = url
                inventory_movie.validate(observation, DIGEST)
        for url in (None, 4, 'Interface/FavoritesMenu.swf',
                    'Custom/Interface/InventoryMenu.swf', 'inventorymenu.swf',
                    'Interface/InventoryMenu.swf?fake'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                observation = sample()
                observation['assetIdentity']['movieUrl'] = url
                inventory_movie.validate(observation, DIGEST)
        closed = sample(opened=False)
        closed['assetIdentity']['movieUrl'] = RESOURCE
        with self.assertRaises(ValueError):
            inventory_movie.validate(closed, DIGEST)

    def test_open_action_checks_original_and_projected_receipt(self):
        action = 'inventory-open'
        result = {'gameplay': {'completed': True, 'action': action},
                  'inventory': {'open': True, 'paused': True, 'worldCellFormId': CELL},
                  'beforeObservation': observed(4, False), 'afterObservation': observed(7, True)}
        self.assertEqual(inventory_movie.verify_action(result, action, DIGEST, 3), 7)
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(result, action, DIGEST, 4)
        spoofed = deepcopy(result)
        spoofed['gameplay']['completed'] = 1
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(spoofed, action, DIGEST, 3)
        spoofed = deepcopy(result)
        spoofed['afterObservation']['menu']['assetIdentity']['bytes'] += 1
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(spoofed, action, DIGEST, 3)
        spoofed = deepcopy(result)
        spoofed['afterObservation']['providerObservation']['assetIdentity']['sha256'] = 'b2' * 32
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(spoofed, action, DIGEST, 3)
        spoofed = deepcopy(result)
        spoofed['afterObservation']['providerObservation']['worldPaused'] = False
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(spoofed, action, DIGEST, 3)

    def test_navigation_requires_each_original_pre_and_post_input_sample(self):
        action = 'inventory-navigate-skyui'
        before, after = observed(4, True), observed(10, True)
        pressed, moved = observed(6, True), observed(8, True)
        result = {'gameplay': {'completed': True, 'action': action},
                  'inventory': {'open': True, 'paused': True, 'worldCellFormId': CELL,
                                'navigation': {'selected': True, 'inputCount': 1}},
                  'beforeObservation': before, 'afterObservation': after, 'inputSteps': [
                      {'before': before, 'beforeDispatchObservation': pressed, 'after': moved},
                  ]}
        self.assertEqual(inventory_movie.verify_action(result, action, DIGEST, 3), 10)
        del result['inputSteps'][0]['beforeDispatchObservation']
        with self.assertRaises(ValueError):
            inventory_movie.verify_action(result, action, DIGEST, 3)


if __name__ == '__main__':
    unittest.main()
