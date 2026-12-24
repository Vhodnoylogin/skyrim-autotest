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
UNWANTED = 'SKSE/Plugins/hdtSkinnedMeshConfigs/CLAW/CLAWMotionMale.xml'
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


def absence_pins(count):
    return [{'path': f'Textures/Fixture/Optional-{index}.dds', 'absent': True} for index in range(count)]


def missing_row(path):
    return {'path': path, 'status': 'not-found', 'winner': None, 'origins': [],
            'real': None, 'archive': None, 'sha256': None}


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

    def test_negotiated_capacity_is_strict_and_older_bridge_keeps_128(self):
        caps = {'vfsBatchVerification': True}
        self.assertEqual(bridge_vfs.require_capability(caps, count=128), 128)
        with self.assertRaises(ValueError):
            bridge_vfs.require_capability(caps, count=129)
        for value in (True, False, 0, -1, 257, 256.0, '256', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bridge_vfs.require_capability({**caps, 'vfsBatchPathLimit': value})
        self.assertEqual(bridge_vfs.require_capability({**caps, 'vfsBatchPathLimit': 1}, count=1), 1)
        self.assertEqual(bridge_vfs.require_capability({**caps, 'vfsBatchPathLimit': 256}, count=256), 256)

    def test_mixed_expanded_batch_is_read_once_without_dropping_paths(self):
        absent = absence_pins(150)
        self.entries.extend(absent)
        self.reply['files'].extend(missing_row(entry['path']) for entry in absent)
        self.reply['count'] = len(self.entries)
        caps = self.options['capabilities']
        for low_limit in (None, 151):
            with self.subTest(low_limit=low_limit):
                if low_limit is not None:
                    caps['vfsBatchPathLimit'] = low_limit
                with self.assertRaises(ValueError):
                    self.verify()
                self.request.assert_not_called()

        caps['vfsBatchPathLimit'] = 256
        proof = self.verify()
        self.request.assert_called_once()
        paths = [entry['path'] for entry in self.entries]
        self.assertEqual(self.request.call_args.args[2]['paths'], paths)
        self.assertEqual([row['path'] for row in proof['observation']['files']], paths)
        self.assertEqual(len(proof['entries']), 152)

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

    def add_missing(self):
        self.entries.append({'path': UNWANTED, 'absent': True})
        row = missing_row(UNWANTED)
        self.reply['files'].append(row)
        self.reply['count'] += 1
        return row

    def test_mixed_positive_and_absent_expectations_use_one_exact_observation(self):
        missing = self.add_missing()
        proof = self.verify()
        self.assertEqual(proof, self.check_reply())
        self.assertEqual(proof['entries'][-1], {'path': UNWANTED, 'absent': True})
        self.assertEqual(proof['observation']['files'][-1], missing)
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.args[2]['paths'], [DEVBENCH, SUBJECT, UNWANTED])

    def test_uncertain_or_malformed_rows_cannot_prove_absence(self):
        for changes, complete in (
            ({'status': 'file-missing', 'winner': 'Overwrite', 'origins': ['Overwrite'],
              'real': r'D:\MO2\overwrite\stale.xml'}, False),
            ({'status': 'native-unavailable'}, False),
            ({'status': 'not-run'}, False),
            ({'origins': None}, True),
            ({'winner': 'Overwrite'}, True),
            ({'real': r'D:\MO2\overwrite\stale.xml'}, True),
            ({'archive': 'Subject.bsa'}, True),
            ({'sha256': 'a' * 64}, True),
            ({'path': UNWANTED.lower()}, True),
            ({}, False),
        ):
            with self.subTest(changes=changes, complete=complete):
                self.reply = observation()
                self.entries[:] = deepcopy(ENTRIES)
                self.add_missing().update(changes)
                self.reply['complete'] = complete
                with self.assertRaises(ValueError) as caught:
                    self.check_reply()
                self.assertNotIsInstance(caught.exception, bridge_vfs.UnexpectedFiles)

    def test_refusal_preserves_verified_offender_when_another_row_is_unavailable(self):
        offender = self.add_missing()
        mod = 'CLAW Physics - FSMP Lifecycle Qualification'
        relative = UNWANTED.replace('/', '\\')
        offender.update(status='verified', winner=mod, origins=[mod], sha256='e' * 64,
                        real=rf'D:\MO2\mods\{mod}\{relative}')
        self.reply['files'][0].update(status='file-unreadable', sha256=None)
        self.reply['complete'] = False
        with self.assertRaises(bridge_vfs.UnexpectedFiles) as caught:
            self.verify()
        self.request.assert_called_once()
        self.assertEqual(caught.exception.snapshot, self.reply['snapshot'])
        self.assertEqual(caught.exception.files, [offender])
        self.assertNotIn(DRY_TOKEN, str(caught.exception))
        self.assertIsNot(caught.exception.files[0], offender)

    def test_archive_member_is_an_offender_with_no_loose_hash(self):
        offender = self.add_missing()
        offender.update(status='archive-member', winner='Subject', origins=['Subject'], archive='Subject.bsa')
        self.reply['complete'] = False
        with self.assertRaises(bridge_vfs.UnexpectedFiles) as caught:
            self.check_reply()
        self.assertEqual(caught.exception.files, [offender])
        self.assertIsNone(caught.exception.files[0]['sha256'])
        self.reply['snapshot']['observations']['after']['bridgeMutation']['generation'] += 1
        with self.assertRaisesRegex(ValueError, 'changed during observation') as divergent:
            self.check_reply()
        self.assertNotIsInstance(divergent.exception, bridge_vfs.UnexpectedFiles)

    def test_bad_winner_identity_is_never_structured_conflict_evidence(self):
        for status, changes in (
                ('verified', {'winner': 'Stranger'}),
                ('verified', {'real': 'relative.xml'}),
                ('verified', {'sha256': 'a' * 63}),
                ('archive-member', {'archive': ''}),
                ('archive-member', {'real': r'D:\MO2\mods\Subject\real.xml'}),
        ):
            with self.subTest(status=status, changes=changes):
                self.reply = observation()
                self.entries[:] = deepcopy(ENTRIES)
                row = self.add_missing()
                row.update(status=status, winner='Subject', origins=['Subject'])
                if status == 'verified':
                    row.update(real=r'D:\MO2\mods\Subject\real.xml', sha256='e' * 64)
                else:
                    row['archive'] = 'Subject.bsa'
                    self.reply['complete'] = False
                row.update(changes)
                with self.assertRaises(ValueError) as caught:
                    self.check_reply()
                self.assertNotIsInstance(caught.exception, bridge_vfs.UnexpectedFiles)

    def test_negative_declarations_must_be_unambiguous(self):
        for invalid in ({'path': UNWANTED, 'absent': False}, {'path': UNWANTED, 'absent': 1},
                        {'path': UNWANTED, 'absent': True, 'sha256': 'a' * 64},
                        {'path': UNWANTED, 'absent': True, 'real': r'D:\MO2\overwrite\file.xml'}):
            with self.subTest(invalid=invalid):
                self.entries[:] = [invalid]
                with self.assertRaises(ValueError):
                    self.verify()
        self.request.assert_not_called()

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
