"""Offline release-custody regressions for original Polygon packets."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.release_packet import read_packet


class ReleasePacketTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run = self.root / 'runtime' / 'runs' / '20261124-111130-4d4b24'
        self.folder = self.root / 'qualifications' / 'release-se'
        self.path = self.folder / 'packet.json'
        review = self.write_file(self.folder / 'full-cycle-verification.json', b'{"qualification":"verified"}')
        inputs = self.write_file(self.folder / 'qualification-inputs.json', b'{"configurationValid":true}')
        self.state = self.write_file(self.run / 'state.json', b'{"done":true}')
        self.result = self.write_file(self.run / 'result.json', b'{"result":"passed"}')
        self.save = self.write_file(self.run / 'test-profile' / 'saves' / 'slot.ess', b'sample save bytes')
        self.accounting = self.write_file(self.root / 'accounting.json', b'{}')
        self.packet = {'schemaVersion': 1, 'kind': 'tool-qualification-result',
                       'id': 'release-se', 'orderId': 'release-se-order', 'attemptId': 'qualification-release-se',
                       'runDirectory': str(self.run), 'executionOutcome': 'passed', 'actualGameStarts': 1,
                       'restored': True, 'collectionFinished': True, 'collectionFindings': [],
                       'fullCycleVerification': review, 'fullCycleInputs': inputs,
                       'files': [self.state, self.result, self.save, review, inputs, self.accounting],
                       'profileArchivePins': [self.save],
                       'testResult': {'testingStarted': True, 'subjectMismatchObserved': False,
                                      'interruptionObserved': False}}

    @staticmethod
    def write_file(path, raw):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}

    def packet_sha256(self):
        return self.write_file(self.path, json.dumps(self.packet).encode())['sha256']

    def test_accepts_original_packet_and_full_file_inventory(self):
        self.packet['files'].extend((self.accounting, self.state))
        sha256 = self.packet_sha256()
        self.assertEqual(read_packet(self.path, sha256), {
            'runDirectory': self.run, 'recordedReview': {'qualification': 'verified'},
            'inputProof': {'configurationValid': True}, 'packetSha256': sha256,
            'runArchiveFiles': 3, 'packetId': 'release-se', 'orderId': 'release-se-order',
            'attemptId': 'qualification-release-se'})

    def test_refuses_nonindependent_checksum_and_nonpassing_packet(self):
        before = self.packet_sha256()
        self.packet['testResult']['testingStarted'] = False
        after = self.packet_sha256()
        with self.assertRaisesRegex(ValueError, 'SHA-256 does not match'):
            read_packet(self.path, before)
        with self.assertRaisesRegex(ValueError, 'factual, passing'):
            read_packet(self.path, after)
        self.packet['testResult']['testingStarted'] = True
        self.packet['actualGameStarts'] = True
        with self.assertRaisesRegex(ValueError, 'one native start'):
            read_packet(self.path, self.packet_sha256())

    def test_membership_and_original_bytes_are_both_required(self):
        sha256 = self.packet_sha256()
        additional = self.run / 'unrecorded-file.txt'
        additional.write_bytes(b'not in original packet')
        with self.assertRaisesRegex(ValueError, 'complete original run archive'):
            read_packet(self.path, sha256)
        additional.unlink()
        Path(self.save['path']).write_bytes(b'changed save')
        with self.assertRaisesRegex(ValueError, 'SHA-256 does not match'):
            read_packet(self.path, sha256)

    def test_controls_must_be_original_nearby_pinned_receipts(self):
        moved = self.write_file(self.root / 'qualification-inputs.json', b'{"configurationValid":true}')
        self.packet['fullCycleInputs'] = moved
        self.packet['files'].append(moved)
        with self.assertRaisesRegex(ValueError, 'pinned original fullCycleInputs receipt'):
            read_packet(self.path, self.packet_sha256())

    def test_conflicting_archive_pins_are_refused(self):
        for original in (self.state, self.accounting):
            duplicate = {**original, 'sha256': 'd' * 64}
            with self.subTest(duplicate=duplicate):
                self.packet['files'].append(duplicate)
                with self.assertRaisesRegex(ValueError, 'Duplicate or conflicting'):
                    read_packet(self.path, self.packet_sha256())
                self.packet['files'].pop()

    def test_profile_archive_inventory_matches_original_pins(self):
        self.packet['profileArchivePins'] = [self.result]
        with self.assertRaisesRegex(ValueError, 'Profile archive pins disagree'):
            read_packet(self.path, self.packet_sha256())

    def test_refuses_linked_entry_even_with_correct_bytes(self):
        sha256 = self.packet_sha256()
        save = Path(self.save['path'])
        target = self.root / 'outside-save.ess'
        target.write_bytes(save.read_bytes())
        save.unlink()
        try:
            save.hardlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('hard links are unavailable on this filesystem')
        with self.assertRaisesRegex(ValueError, 'linked or nonordinary'):
            read_packet(self.path, sha256)

    def test_refuses_nonabsolute_run_path(self):
        self.packet['runDirectory'] = str(self.run.relative_to(self.root))
        with self.assertRaisesRegex(ValueError, 'absolute original path'):
            read_packet(self.path, self.packet_sha256())


if __name__ == '__main__':
    unittest.main()
