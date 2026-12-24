"""World Observer root tokens identify sampled trees independently of handles."""
import copy
import unittest

from skyrim_autotest import inspect_extension
from test_inspect_extension import GAME, GEOMETRY, observer_export, observer_snapshot


class ObserverRootConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.request = copy.deepcopy(GEOMETRY)
        self.reply = observer_snapshot()
        self.reply['refs'][0]['rootIdentity'] = {'firstPerson': False, 'sampledRootToken': 3}
        self.reply['nodes'][0]['rootIdentity'] = {'firstPerson': False, 'sampledRootToken': 3}

    def validate(self):
        return inspect_extension.snapshot_cursor(observer_export(), self.request, self.reply, GAME, 1,
                                                 {'session': 'synthetic-session'}, None)

    def add_node(self, name, *, first_person=False, token=3):
        query = {**self.request['nodes'][0], 'name': name, 'firstPerson': first_person}
        row = copy.deepcopy(self.reply['nodes'][0])
        row.update(name=name, firstPerson=first_person,
                   rootIdentity={'firstPerson': first_person, 'sampledRootToken': token})
        self.request['nodes'].append(query)
        self.reply['nodes'].append(row)

    def test_same_tree_accepts_a_common_token_and_refuses_a_conflicting_token(self):
        original = copy.deepcopy(self.reply)
        self.validate()
        self.assertEqual(self.reply, original)
        self.reply['nodes'][0]['rootIdentity']['sampledRootToken'] = 4
        with self.assertRaisesRegex(ValueError, 'same sampled scene root'):
            self.validate()

    def test_node_only_snapshot_rejects_two_tokens_for_the_same_tree(self):
        self.add_node('NPC Head [Head]', token=4)
        self.request['refs'] = []
        self.reply['refs'] = []
        export = observer_export()
        export['resultTypes'].pop('refs.0.position')
        with self.assertRaisesRegex(ValueError, 'same sampled scene root'):
            inspect_extension.snapshot_cursor(export, self.request, self.reply, GAME, 1,
                                              {'session': 'synthetic-session'}, None)

    def test_first_person_has_its_own_token_and_must_agree_with_other_first_person_nodes(self):
        self.add_node('First Person Head', first_person=True, token=4)
        self.validate()
        self.add_node('First Person Hand', first_person=True, token=5)
        with self.assertRaisesRegex(ValueError, 'same sampled scene root'):
            self.validate()

    def test_legacy_rows_with_omitted_root_identity_remain_readable(self):
        self.reply['refs'][0].pop('rootIdentity')
        self.validate()
        self.reply['nodes'][0].pop('rootIdentity')
        self.validate()

    def test_null_known_world_root_cannot_also_identify_an_available_world_node(self):
        self.reply['refs'][0].update(loaded3D=False, sceneTransform=None,
                                    rootIdentity={'firstPerson': False, 'sampledRootToken': None})
        with self.assertRaisesRegex(ValueError, 'same sampled scene root'):
            self.validate()


if __name__ == '__main__':
    unittest.main()
