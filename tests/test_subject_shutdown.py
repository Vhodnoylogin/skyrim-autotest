import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest

from skyrim_autotest import cli, mapped_images, minidump, subject_shutdown
from skyrim_autotest.restart_budget import digest


BIRTH = 1780000000
EXIT = 0xC0000005
EXE = r'C:\Games\SkyrimSE.exe'
IMAGE = r'C:\MO2\mods\Subject\Subject.dll'
SHA = 'a' * 64
GAME = {'pid': 1234, 'birth': minidump.FILETIME_EPOCH + BIRTH * 10_000_000, 'path': EXE}
EXE_BASE = 0x100000
DLL_BASE = 0x500000
IMAGE_SIZE = 0x4000
SUBJECT = {'subject.dll': SHA}


def dump_bytes(*, pid=GAME['pid'], born=BIRTH, code=EXIT, timestamp=BIRTH + 3, path=IMAGE,
               base=DLL_BASE, fault=DLL_BASE + 7):
    header = struct.pack('<4sIIIIIQ', b'MDMP', 0xA793, 3, 32, 0, timestamp, 0)
    misc = struct.pack('<IIII', 16, 3, pid, born)
    exception = bytearray(168)
    struct.pack_into('<I', exception, 8, code)
    struct.pack_into('<Q', exception, 24, fault)
    modules = bytearray(220)
    struct.pack_into('<I', modules, 0, 2)
    start = len(header) + 36
    names_at = start + len(misc) + len(exception) + len(modules)
    names = bytearray()
    for i, (address, name) in enumerate(((EXE_BASE, EXE), (base, path))):
        data = name.encode('utf-16-le')
        struct.pack_into('<QIIII', modules, 4 + 108 * i, address, IMAGE_SIZE, 0, 0, names_at + len(names))
        names.extend(struct.pack('<I', len(data)) + data)
    table = b''
    for kind, chunk in ((15, misc), (6, exception), (4, modules)):
        table += struct.pack('<III', kind, len(chunk), start)
        start += len(chunk)
    return header + table + misc + exception + modules + names


def observation(status, time, *, phase='stop-and-restore', code=EXIT):
    common = {'schemaVersion': 1, 'status': status, 'observedAtUtc': time, 'phase': phase,
              'identity': GAME, 'expectedIdentity': GAME, 'identityVerified': True, 'handleRetained': True}
    if status == 'exited':
        common.update(firstExitObservedAtUtc=time, exitCode=code, exitCodeHex=f'0x{code:08X}', exitCodeAvailable=True)
    return common


class SubjectShutdown(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / 'run-id'
        self.directory.mkdir()
        self.dump = self.directory.parent / 'retained.dmp'
        self.dump.write_bytes(dump_bytes())
        from datetime import datetime, timezone
        alive, exited = [datetime.fromtimestamp(BIRTH + offset, timezone.utc).isoformat() for offset in (2, 4)]
        dependencies = {'subject_read': {'modules': SUBJECT}}
        self.image = {'path': IMAGE, 'sha256': SHA, 'basis': mapped_images.BASIS,
                      'mapping': {'base': str(DLL_BASE), 'size': str(IMAGE_SIZE)},
                      'backing': {'physicalPath': IMAGE, 'ntPath': r'\Device\HarddiskVolume3\MO2\Subject.dll',
                                  'volumeSerial': '1', 'fileId': 'a' * 16, 'size': '1024',
                                  'createdTime': '1', 'lastWriteTime': '2'}}
        self.state = {'id': 'run-id', 'done': True, 'restored': True, 'game': GAME, 'collectionComplete': True,
                      'result': 'failed',
                      'configuration': {'inspect_dependencies': dependencies},
                      'executionStages': [{'name': 'scenario', 'status': 'completed'}],
                      'inspectDependencyAdmission': {'context': {'game': GAME, 'policySha256': digest(dependencies)},
                                                     'modules': {'subject.dll': self.image}},
                      'inspectDependencyModuleEvidenceVersion': 1,
                      'gameProcessObservations': [observation('running', alive), observation('exited', exited)],
                      'gameTermination': {'game': GAME, 'kind': 'abnormal_exit', 'exitCode': EXIT,
                                          'identityVerified': True, 'exitCodeAvailable': True, 'forcedGameStop': False}}

    def write(self, **result_overrides):
        result = {key: self.state[key] for key in ('id', 'result', 'restored', 'collectionComplete', 'gameTermination',
                                                 'inspectDependencyAdmission')}
        result.update(result_overrides)
        (self.directory / 'state.json').write_text(json.dumps(self.state), encoding='utf8')
        (self.directory / 'result.json').write_text(json.dumps(result), encoding='utf8')

    def review(self, modules=SUBJECT):
        return subject_shutdown.review(self.directory, subject='Subject', modules=modules, dump=self.dump)

    def test_exact_dump_and_admitted_image(self):
        self.write()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = cli.main(['review-shutdown', '--run-directory', str(self.directory), '--subject-mod', 'Subject',
                               '--subject-module', f'Subject.dll={SHA}', '--dump', str(self.dump)])
        value = json.loads(output.getvalue())
        self.assertEqual(status, 0)
        self.assertEqual(value['status'], 'fault-in-declared-subject-image')
        self.assertEqual(value['subjectOwnership'], 'operator-declared')
        self.assertEqual(value['fault'], {'module': 'subject.dll', 'sha256': SHA, 'rva': 7})
        self.assertEqual(value['subject']['verdict'], 'passed')
        self.assertEqual(value['originalResult'], 'failed')
        self.assertEqual(value['nativeExit']['code'], EXIT)
        self.assertEqual(value['restoration'], 'restored')
        self.assertEqual(json.loads((self.directory / 'result.json').read_bytes())['result'], 'failed')

    def test_matching_dump_with_wrong_subject_image_identity_is_undetermined(self):
        self.write()
        for changed in ({'fault': EXE_BASE + 5}, {'path': r'C:\Foreign\Subject.dll'},
                        {'base': DLL_BASE + 0x10000, 'fault': DLL_BASE + 0x10001}):
            with self.subTest(changed=changed):
                self.dump.write_bytes(dump_bytes(**changed))
                value = self.review()
                self.assertEqual(value['status'], 'undetermined')
                self.assertIn('dump', value)
                self.assertNotIn('fault', value)

    def test_foreign_or_corrupt_dump_is_not_bound(self):
        self.write()
        for changed in ({'pid': 2345}, {'born': BIRTH + 1}, {'code': 0x80000003}, {'timestamp': BIRTH - 1},
                        {'base': EXE_BASE + 0x1000, 'fault': EXE_BASE + 0x1001}):
            with self.subTest(changed=changed):
                self.dump.write_bytes(dump_bytes(**changed))
                value = self.review()
                self.assertEqual(value['status'], 'undetermined')
                self.assertNotIn('dump', value)

    def test_unadmitted_or_conflicting_subject_ownership_is_undetermined(self):
        self.write()
        self.assertEqual(self.review({})['status'], 'undetermined')
        self.assertEqual(self.review({'subject.dll': 'b' * 64})['status'], 'undetermined')
        self.write(inspectDependencyAdmission=None)
        self.assertEqual(self.review()['status'], 'undetermined')
        self.state['inspectDependencyAdmission']['context']['game'] = {**GAME, 'birth': GAME['birth'] + 1}
        self.write()
        self.assertEqual(self.review()['status'], 'undetermined')

    def test_exit_before_shutdown_does_not_relabel_a_failed_subject(self):
        self.state['gameProcessObservations'][-1]['phase'] = 'subject-check'
        self.state['executionStages'][0].update(status='failed', failure={'kind': 'assertion_failed'})
        self.state['restored'] = False
        self.write()
        value = self.review()
        self.assertEqual(value['status'], 'undetermined')
        self.assertNotIn('dump', value)
        self.assertEqual(value['subject']['verdict'], 'failed')
        self.assertEqual(value['restoration'], 'unconfirmed')

    def test_clean_exit_and_missing_dump(self):
        self.write()
        self.dump.unlink()
        self.assertEqual(self.review()['status'], 'undetermined')
        self.state['gameProcessObservations'][-1].update(exitCode=0, exitCodeHex='0x00000000')
        self.state['gameTermination'].update(exitCode=0, kind='normal_close')
        self.state['result'] = 'passed'
        self.write()
        self.assertEqual(self.review()['status'], 'no-shutdown-crash')
