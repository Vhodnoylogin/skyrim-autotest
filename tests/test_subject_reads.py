"""The subject is synthetic. Mod-specific read declarations live with the mod."""
import copy
import unittest

from skyrim_autotest.restart_budget import digest
from skyrim_autotest.subject_reads import missing_reply, resolve_read, validate_config


class SubjectReads(unittest.TestCase):
    def setUp(self):
        self.doc = {'schemaVersion': 1, 'editions': ['se', 'vr'], 'script': 'TestNative',
                    'reads': {'Status': 'int', 'Parts': 'string[]', 'Ready': 'bool'}}
        self.policy = {'document': self.doc, 'sha256': digest(self.doc), 'actors': ['0x00000014']}
        self.config = {'game_edition': 'se', 'subject_reads': self.policy}
        self.call = {'action': 'call', 'script': 'TestNative', 'function': 'Status',
                     'args': [{'form': '0x14'}]}
        self.step = {'tool': 'papyrus', 'poll': True, 'args': self.call}

    def test_only_operator_can_register_reads(self):
        original = copy.deepcopy(self.config)
        self.assertIsNone(validate_config(self.config))
        self.assertEqual(resolve_read(self.step, self.config), 'int')
        self.assertEqual(self.config, original)
        self.step['subject_reads'] = self.policy
        for config in (None, {}, {'game_edition': 'se'}):
            self.assertIsNone(validate_config(config))
            self.assertIsNone(resolve_read(self.step, config))
            self.assertIsNone(missing_reply(self.step, None, config))
        self.doc['reads']['Mutate'] = 'bool'
        with self.assertRaisesRegex(ValueError, 'pin'):
            resolve_read(self.step, self.config)

    def test_config_entrypoint_validates_registration_and_version(self):
        from skyrim_autotest import config
        from unittest.mock import patch
        import tempfile

        with tempfile.TemporaryDirectory() as folder, patch.object(config.P, 'value', {}):
            raw = dict(config.template('se'), subject_reads=self.policy)
            selected = config.configure(raw, folder)
            self.assertEqual(selected['subject_reads'], self.policy)
            raw['subject_reads']['actors'].append('0x15')
            raw['subject_reads']['document']['reads']['Mutate'] = 'int'
            self.assertEqual(selected['subject_reads']['actors'], ['0x00000014'])
            self.assertEqual(resolve_read(self.step, selected), 'int')
            self.assertNotIn('Mutate', config.P.value['subject_reads']['document']['reads'])
            raw['subject_reads'] = config.P.snapshot()['subject_reads']
            for disposable in (selected, config.P.snapshot()):
                disposable['subject_reads']['actors'].append('0x15')
                disposable['subject_reads']['document']['reads'].clear()
                self.assertEqual(resolve_read(self.step, config.P.snapshot()), 'int')
                self.assertEqual(config.P.value['subject_reads']['actors'], ['0x00000014'])
            for bad in (dict(raw, schemaVersion=True), dict(raw, schemaVersion=1.0),
                        dict(raw, subject_reads=dict(selected['subject_reads'], actors=['0x0']))):
                with self.assertRaises(config.ConfigurationError):
                    config.configure(bad, folder)

    def test_qualification_must_not_retry_an_incomplete_actor_read(self):
        from skyrim_autotest.qualification_steps import _verify_journal_result

        self.step['assert'] = [{'path': 'returned', 'equals': 5}]
        final = {'called': True, 'returnedType': 'Int', 'returned': 5}
        initial = dict(final, returned=4)
        def verify(reply):
            slot = {'proof': {'requestAttempts': 2}, 'seenAttempts': {1, 2},
                    'rawDigest': digest(final), 'declared': self.step,
                    'returned': {i: (i, {'args': self.call, 'result': result})
                                 for i, result in enumerate([reply, final], 1)}}
            _verify_journal_result(slot, configuration=self.config)
        verify(initial)
        for reply in (dict(initial, called=False), dict(initial, returned=True),
                      dict(initial, returnedType='Float'), final):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                verify(reply)

    def test_edition_default_is_vr(self):
        del self.config['game_edition']
        for editions, accepted in ((['vr'], True), (['se'], False)):
            self.doc['editions'] = editions
            self.policy['sha256'] = digest(self.doc)
            if accepted:
                self.assertEqual(resolve_read(self.step, self.config), 'int')
            else:
                with self.assertRaisesRegex(ValueError, 'edition'):
                    validate_config(self.config)

    def test_deny_invalid_or_ambiguous_operator_policy(self):
        for row in (None, {}, {**self.policy, 'sha256': '0'*64}, {**self.policy, 'self': True},
                    *({**self.policy, 'actors': forms} for forms in
                      ([], '0x14', ['0x0'], [True], ['0x14', '0x000014'], ['0xFFFFFFFFF']))):
            with self.subTest(row=row), self.assertRaises(ValueError):
                validate_config({'subject_reads': row})

    def test_reject_even_pinned_invalid_declarations(self):
        for changes in ({'schemaVersion': True}, {'schemaVersion': 2}, {'editions': ['se', 'se']},
                        {'editions': ['se', 'other']}, {'script': 'bad.name'}, {'effect': 'read'},
                        {'reads': {}}, {'reads': {'Bad': 'none'}}, {'reads': {'X': 'bool', 'x': 'int'}},
                        {'reads': {'x()': 'int'}}, {'reads': {'X': ['string']}}):
            doc = {**self.doc, **changes}
            self.policy.update(document=doc, sha256=digest(doc))
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_config(self.config)

    def test_only_exact_literal_global_call_can_poll(self):
        for change in ({'tool': 'inspect'}, {'poll': 1}, {'poll': False}):
            self.assertIsNone(resolve_read({**self.step, **change}, self.config))
        for patch in ({'script': 'Other'}, {'function': 'GetUnregistered'}, {'action': 'describe'},
                      {'function': ['Status']}, {'self': {'form': '0x14'}}, {'other': True},
                      {'args': []}, {'args': [{'form': '0x14'}, 1]}, {'args': [{'form': '0x15'}]},
                      {'args': [{'form': '0x14', 'other': 1}]}, {'args': [{'form': '0x0'}]},
                      {'args': [{'form': {'$state': 'probeObject'}}]}, {'timeoutMs': 0},
                      {'timeoutMs': True}, {'timeoutMs': 12001}):
            with self.subTest(patch=patch):
                self.assertIsNone(resolve_read({**self.step, 'args': {**self.call, **patch}}, self.config))
        self.call['timeoutMs'] = 12000
        self.assertEqual(resolve_read(self.step, self.config), 'int')

    def test_reply_type_and_value_are_both_required(self):
        reply = {'called': True, 'returnedType': 'Int', 'returned': 0}
        self.assertIsNone(missing_reply(self.step, reply, self.config))
        for key in reply:
            without = {k: v for k, v in reply.items() if k != key}
            self.assertEqual(missing_reply(self.step, without, self.config), key)
        for key, bad in (('called', 1), ('returnedType', 'bool'), ('returned', True),
                         ('returned', 1.0), ('returned', 2**31)):
            self.assertEqual(missing_reply(self.step, {**reply, key: bad}, self.config), key)

    def test_empty_string_array_is_real_evidence_and_bad_elements_are_not(self):
        self.call['function'] = 'Parts'
        for value, result in (([], None), (['fragment'], None), ([False], 'returned'),
                              (['a', 1], 'returned'), (['x' * 4097], 'returned'), ('', 'returned')):
            reply = {'called': True, 'returnedType': 'string[]', 'returned': value}
            self.assertEqual(missing_reply(self.step, reply, self.config), result)
