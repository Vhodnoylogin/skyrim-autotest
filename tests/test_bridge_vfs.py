"""Verify a Bridge 2.3.7 VFS response without calling a running service."""
from copy import deepcopy
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import bridge_vfs


PROFILES = r'D:\MO2\profiles'
PROFILE = 'Autotest-Run'
PROFILE_DIR = PROFILES + '\\' + PROFILE
CONTEXT = {'serverBootId': 'bridge-boot', 'instanceId': 'exact-instance', 'profile': PROFILE,
           'profilesPath': PROFILES, 'mo2Pid': 24}
DEVBENCH = 'SKSE/Plugins/DevBench.dll'
SUBJECT = 'SKSE/Plugins/Subject.dll'
ENTRIES = [
    {'path': DEVBENCH, 'sha256': 'a' * 64, 'real': r'D:\MO2\overwrite\SKSE\Plugins\DevBench.dll'},
    {'path': SUBJECT, 'sha256': 'b' * 64, 'real': r'D:\MO2\overwrite\SKSE\Plugins\Subject.dll'},
]
DRY_TOKEN = 'test-credential'


def observation():
    before = {'serverBootId': CONTEXT['serverBootId'], 'instanceId': CONTEXT['instanceId'], 'profile': PROFILE,
              'profilePath': PROFILE_DIR, 'modCount': 23, 'modOrderSha256': 'c' * 64, 'pluginCount': 12,
              'pluginOrderSha256': 'd' * 64, 'bridgeMutation': {'generation': 5, 'active': False}}
    snapshot = {'state': 'no-observed-divergence', 'observations': {'before': before, 'after': deepcopy(before)},
                'nativeAtomic': False, 'diskAtomic': False, 'externalWritersTracked': False,
                'unobservedIntermediateChangesPossible': True, 'mappingRechecked': True}
    files = [{**entry, 'status': 'verified', 'winner': 'Overwrite', 'origins': ['Overwrite', 'Example Alt'],
              'archive': None} for entry in deepcopy(ENTRIES)]
    return {'profile': PROFILE, 'count': len(files), 'complete': True, 'snapshot': snapshot, 'files': files}


class BridgeVfsTests(unittest.TestCase):
    def setUp(self):
        self.reply = observation()
        self.entries = deepcopy(ENTRIES)
        self.request = Mock(return_value=self.reply)
        self.options = {'context': CONTEXT, 'profile_dir': PROFILE_DIR, 'entries': self.entries,
                        'capabilities': {'vfsBatchVerification': True}, 'request': self.request,
                        'port': 8910, 'token': DRY_TOKEN, 'deadline': time.monotonic() + 5}

    def verify(self):
        return bridge_vfs.verify(**self.options)

    def check_reply(self):
        return bridge_vfs.validate_reply(context=CONTEXT, profile_dir=PROFILE_DIR, entries=self.entries,
                                         reply=self.reply)

    def test_exact_targeted_batch_and_pure_archived_readback(self):
        self.entries[0]['path'] = r'SKSE\Plugins\DevBench.dll'
        self.reply['files'][0]['real'] = '\\\\?\\' + self.reply['files'][0]['real']
        result = self.verify()
        self.assertEqual(result, self.check_reply())
        self.assertEqual([entry['path'] for entry in result['entries']], [DEVBENCH, SUBJECT])
        self.assertEqual(result['entries'][0]['real'], ENTRIES[0]['real'].lower())
        self.assertNotIn(DRY_TOKEN, str(result))
        call, = self.request.call_args_list
        self.assertEqual(call.args, (8910, 'vfs/verify', {
            'paths': [DEVBENCH, SUBJECT],
            'expectedServerBootId': CONTEXT['serverBootId'],
            'expectedInstance': CONTEXT['instanceId'],
            'expectedProfile': PROFILE,
        }))
        self.assertEqual(call.kwargs['token'], DRY_TOKEN)
        self.assertTrue(0 < call.kwargs['timeout'] <= 5)
        self.reply['files'][0]['real'] = 'modified after response'
        self.assertTrue(result['observation']['files'][0]['real'].startswith('\\\\?\\'))

    def test_requests_need_exact_capability_and_owned_profile_directory(self):
        self.options['capabilities'] = {'vfsBatchVerification': 1}
        with self.assertRaisesRegex(ValueError, 'advertise'):
            self.verify()
        self.options['capabilities'] = {'vfsBatchVerification': True}
        self.options['profile_dir'] = r'D:\AnotherMO2\profiles\Autotest-Run'
        with self.assertRaisesRegex(ValueError, 'exact owned Bridge profile directory'):
            self.verify()
        self.request.assert_not_called()

    def test_rejects_unsafe_data_paths_before_request(self):
        for invalid in ('../x.dll', r'..\x.dll', './x.dll', '/x.dll', r'D:\x.dll', r'\x.dll',
                        r'\\server\share\x.dll', 'a//x.dll', 'aux.dll', 'a/x.dll:stream',
                        'a/x.dll. ', 'a/x\0.dll', '\ud800', '界' * 350):
            with self.subTest(invalid=invalid):
                self.entries[0]['path'] = invalid
                with self.assertRaisesRegex(ValueError, 'Data-relative path'):
                    self.verify()
        self.request.assert_not_called()

    def test_rejects_duplicate_case_alias_or_invalid_physical_path(self):
        self.entries[1]['path'] = DEVBENCH.lower()
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            self.verify()
        self.entries[1]['path'] = SUBJECT
        self.entries[0]['real'] = r'\\?\GLOBALROOT\Device\HarddiskVolume7\DevBench.dll'
        with self.assertRaisesRegex(ValueError, 'absolute Windows path'):
            self.verify()
        self.request.assert_not_called()

    def test_not_found_does_not_gain_admission_from_complete_batch(self):
        self.reply['files'][0].update(status='not-found', winner=None, origins=[], real=None, sha256=None)
        with self.assertRaisesRegex(ValueError, 'verify a loose file.*DevBench.dll'):
            self.check_reply()

    def test_oversized_reply_cannot_become_durable_launch_evidence(self):
        with patch.object(bridge_vfs, 'MAX_OBSERVATION_BYTES', 100), \
             self.assertRaisesRegex(ValueError, 'journal size bound'):
            self.check_reply()

    def test_file_rows_require_order_archive_marker_winner_hash_and_path(self):
        self.reply['files'].reverse()
        with self.assertRaisesRegex(ValueError, 'out-of-order'):
            self.check_reply()
        for field, value, reason in (('archive', 'Alternative.bsa', 'verify a loose file'),
                                     ('winner', 'Example Alt', 'winner or origins'),
                                     ('status', 'file-changed', 'verify a loose file'),
                                     ('real', r'D:\MO2\mods\Example Alt\SKSE\Plugins\DevBench.dll', 'physical winner'),
                                     ('sha256', 'b' * 64, 'SHA-256')):
            with self.subTest(field=field):
                self.reply = observation()
                self.reply['files'][0][field] = value
                with self.assertRaisesRegex(ValueError, reason):
                    self.check_reply()

    def test_before_and_after_context_and_consistency_are_checked_independently(self):
        for field, value in (('serverBootId', 'later-boot'), ('instanceId', 'different-instance'),
                             ('profilePath', r'D:\MO2\profiles\Different'), ('modCount', True),
                             ('pluginOrderSha256', 'g' * 64), ('bridgeMutation', {'generation': 5, 'active': 0})):
            with self.subTest(field=field):
                self.reply = observation()
                self.reply['snapshot']['observations']['after'][field] = value
                with self.assertRaisesRegex(ValueError, 'snapshot'):
                    self.check_reply()
        for field, value in (('modOrderSha256', 'e' * 64), ('bridgeMutation', {'generation': 6, 'active': False})):
            with self.subTest(field=field):
                self.reply = observation()
                self.reply['snapshot']['observations']['after'][field] = value
                with self.assertRaisesRegex(ValueError, 'changed during observation'):
                    self.check_reply()
        self.reply = observation()
        self.reply['snapshot'].update(state='diverged', reason='native-mapping-changed')
        with self.assertRaisesRegex(ValueError, 'incomplete or divergent'):
            self.check_reply()
        self.reply = observation()
        self.reply['snapshot']['externalWritersTracked'] = True
        with self.assertRaisesRegex(ValueError, 'snapshot consistency contract'):
            self.check_reply()

    def test_result_must_arrive_before_original_deadline(self):
        self.options['deadline'] = 101.
        with patch.object(bridge_vfs.time, 'monotonic', side_effect=(100., 101.)):
            with self.assertRaisesRegex(TimeoutError, 'deadline expired'):
                self.verify()
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.kwargs['timeout'], 1.)

    def test_transport_failure_is_not_retried_or_archived_verbatim(self):
        error = RuntimeError(DRY_TOKEN + ' server diagnostics')
        error.status = 409
        self.request.side_effect = error
        with self.assertRaisesRegex(OSError, 'read-only request failed \\(HTTP 409\\)') as refused:
            self.verify()
        self.assertNotIn(DRY_TOKEN, str(refused.exception))
        self.request.assert_called_once()
