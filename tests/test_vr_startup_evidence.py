"""Offline retained room-setup records and bounded temporary append logs."""
from datetime import datetime
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import vr_startup_evidence as evidence


CAL = 'Sun Nov 22 2026 13:42:23.428 [Info] - [System] Launching room setup, because calibration state was 201.'
REQ = ('Sun Nov 22 2026 13:42:23.428 [Info] - '
       '[OnMsg_LaunchApplication( openvr.tool.steamvr_room_setup )] from 41480: vrmonitor')
CON = ('Sun Nov 22 2026 13:42:24.340 [Info] - AppInfoManager.ProcessConnected BEGIN 10724 '
       'C:\\Program Files (x86)\\Steam\\steamapps\\common\\SteamVR\\tools\\steamvr_room_setup\\win64\\steamvr_room_setup.exe '
       '1 openvr.tool.steamvr_room_setup')
ARMED = datetime(2026, 11, 22, 13, 42, 21).timestamp()
NOW = datetime(2026, 11, 22, 13, 42, 30).timestamp()


def line(message, second=25):
    return f'Sun Nov 22 2026 13:42:{second:02d}.000 [Info] - {message}\n'


class RoomProofTests(unittest.TestCase):
    def proof(self, monitor=CAL + '\n', server=REQ + '\n' + CON + '\n', armed=ARMED, now=NOW):
        return evidence.room_proof(monitor, server, armed, now)

    def test_real_successful_r04_records_reproduce_exact_retained_proof(self):
        proof = self.proof()
        self.assertEqual(proof['vrmonitorPid'], 41480)
        self.assertEqual(proof['roomPid'], 10724)
        self.assertEqual(proof['connectedAt'], datetime(2026, 11, 22, 13, 42, 24, 340000).timestamp())
        self.assertEqual(proof['records'], [CAL, REQ, CON])
        self.assertEqual(proof['recordSha256'], '991d4bd15dff04351b6ab77adbd7439279a962adc924f375816580345f50243d')
        self.assertNotIn('pendingDisconnect', proof)

    def test_partial_or_prearm_route_is_incomplete_not_a_ready_scene(self):
        for monitor, server in [(CAL, REQ + '\n' + CON + '\n'),
                                (CAL + '\n', REQ + '\n' + CON),
                                (CAL + '\n', REQ + '\n'), ('', REQ + '\n' + CON + '\n')]:
            with self.subTest(monitor=monitor, server=server):
                self.assertIsNone(self.proof(monitor, server))
        self.assertIsNone(self.proof(armed=datetime(2026, 11, 22, 13, 42, 24).timestamp()))
        self.assertIsNone(self.proof(server=REQ + '\n' + CON + '\n' + 'partial newer transition'))

    def test_failed_vr13b_quit_and_kill_are_terminal_even_before_complete_connection(self):
        for action in ('Sending Quit event to process 9884: SkyrimVR',
                       "Kill process 9884: SkyrimVR because it didn't quit in time"):
            with self.subTest(action=action), self.assertRaisesRegex(evidence.Refused, 'Skyrim'):
                self.proof(server=REQ + '\n' + line(action))

    def test_any_other_exact_native_scene_connection_is_refused(self):
        for image, app in [('SkyrimVR.exe', 'system.generated.skyrimvr'),
                           ('OtherScene.exe', 'other.scene'),
                           ('steamvr_room_setup.exe', 'other.scene')]:
            server = REQ + '\n' + line('AppInfoManager.ProcessConnected BEGIN 9 C:\\Runtime\\' + image + ' 1 ' + app)
            with self.subTest(image=image, app=app), self.assertRaisesRegex(evidence.Refused, 'Another native scene'):
                self.proof(server=server)

    def test_other_scene_disposition_is_not_hidden_by_pending_disconnect(self):
        server = REQ + '\n' + CON + '\n' + line('Process 10724: steamvr_room_setup disconnected')
        self.assertTrue(self.proof(server=server)['pendingDisconnect'])
        server += line('Client 42 C:\\Runtime\\SkyrimVR.exe (VRApplication_Scene) connected', 26)
        with self.assertRaisesRegex(evidence.Refused, 'Another native scene'):
            self.proof(server=server)

    def test_room_quit_or_kill_later_than_connection_invalidates_the_proof(self):
        for action in ('Sending Quit event to process', 'Killing process', 'Kill process'):
            server = REQ + '\n' + CON + '\n' + line(f'{action} 10724: steamvr_room_setup')
            with self.subTest(action=action), self.assertRaisesRegex(evidence.Refused, 'ended or was displaced'):
                self.proof(server=server)

    def test_new_dispatch_reconnect_ambiguous_pid_and_conflicting_path_refuse(self):
        for extra in (REQ, CON, CON.replace('10724', '10725'), CON.replace('SteamVR', 'OtherRuntime')):
            with self.subTest(extra=extra), self.assertRaises(evidence.Refused):
                self.proof(server=REQ + '\n' + CON + '\n' + extra + '\n')
        with self.assertRaisesRegex(evidence.Refused, 'repeated'):
            self.proof(monitor=CAL + '\n' + CAL + '\n')

    def test_retained_r04_same_identity_reconnect_after_disconnect_is_supported(self):
        first = CON.replace('13:42:24.340', '13:42:23.597')
        disconnect = ('Sun Nov 22 2026 13:42:23.734 [Info] - '
                      'Process 10724: steamvr_room_setup disconnected (Thread(0x0000017B55672DA0/0x000)')
        server = REQ + '\n' + first + '\n' + disconnect + '\n'
        self.assertTrue(self.proof(server=server)['pendingDisconnect'])
        proof = self.proof(server=server + CON + '\n')
        self.assertEqual(proof['records'], [CAL, REQ, CON])
        self.assertEqual(proof['recordSha256'], '991d4bd15dff04351b6ab77adbd7439279a962adc924f375816580345f50243d')
        self.assertNotIn('pendingDisconnect', proof)

    def test_disconnect_does_not_admit_changed_identity_or_terminal_transition(self):
        first = CON.replace('13:42:24.340', '13:42:23.597')
        prefix = REQ + '\n' + first + '\n' + line('Process 10724: steamvr_room_setup disconnected', 24)
        for extra in (CON.replace('10724', '10725'), CON.replace('SteamVR', 'OtherRuntime'),
                      line('Sending Quit event to process 10724: steamvr_room_setup', 24) + CON,
                      line('New Connect message from C:\\Other\\SkyrimVR.exe (VRApplication_Scene) (Args: ) 999', 24) + CON):
            with self.subTest(extra=extra), self.assertRaises(evidence.Refused):
                self.proof(server=prefix + extra + '\n')

    def test_auxiliary_native_connections_do_not_claim_a_scene(self):
        auxiliary = ''.join(line(f'AppInfoManager.ProcessConnected BEGIN {100 + kind} '
                                 f'C:\\SteamVR\\helper.exe {kind} openvr.component.helper', 22)
                            for kind in (3, 5, 7, 8))
        proof = self.proof(server=auxiliary + REQ + '\n' + CON + '\n')
        self.assertEqual(proof['records'], [CAL, REQ, CON])

    def test_native_scene_path_and_pid_must_match_the_exact_room_connection(self):
        for path, pid in (('C:\\Other\\steamvr_room_setup.exe', 10724),
                          ('C:\\SteamVR\\steamvr_room_setup.exe', 10725),
                          ('C:\\Other\\SkyrimVR.exe', 10724)):
            scene = line(f'New Connect message from {path} (VRApplication_Scene) '
                         f'(Args: steamvr_room_setup.exe) {pid}', 24)
            with self.subTest(path=path, pid=pid), self.assertRaises(evidence.Refused):
                self.proof(server=REQ + '\n' + scene + CON + '\n')

    def test_bad_calibration_clock_timestamp_and_boundaries_refuse(self):
        for monitor in (CAL.replace('201.', '200.') + '\n', CAL.replace('Nov', 'Bad') + '\n',
                        CAL.replace('22 2026', '32 2026') + '\n'):
            with self.subTest(monitor=monitor), self.assertRaises(evidence.Refused):
                self.proof(monitor=monitor)
        with self.assertRaisesRegex(evidence.Refused, 'future'):
            self.proof(now=ARMED + 1)
        with self.assertRaisesRegex(evidence.Refused, 'regressed'):
            self.proof(server=CON + '\n' + REQ + '\n')
        for armed, now in ((True, NOW), (ARMED, float('nan')), (NOW, ARMED), (10 ** 1000, NOW)):
            with self.subTest(armed=armed, now=now), self.assertRaises(evidence.Refused):
                self.proof(armed=armed, now=now)


class LogTailTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'vrserver.txt'

    def append(self, raw):
        with self.path.open('ab') as stream:
            stream.write(raw)

    def test_arms_at_eof_and_excludes_old_bytes(self):
        self.path.write_bytes(b'old record\n')
        tail = evidence.LogTail(self.path)
        self.assertEqual(tail.read(), '')
        self.append(b'new record\n')
        self.assertEqual(tail.read(), 'new record\n')
        self.assertEqual(tail.read(), 'new record\n')

    def test_prearm_partial_line_cannot_be_completed_into_new_evidence(self):
        self.path.write_bytes(REQ[:-10].encode())
        tail = evidence.LogTail(self.path)
        self.append(REQ[-10:].encode() + b'\n' + CON.encode() + b'\n')
        self.assertEqual(tail.read(), CON + '\n')
        self.assertIsNone(evidence.room_proof(CAL + '\n', tail.read(), ARMED, NOW))

    def test_partial_new_record_is_retained_until_complete(self):
        tail = evidence.LogTail(self.path)
        self.path.write_bytes((REQ + '\n' + CON[:-4]).encode())
        self.assertIsNone(evidence.room_proof(CAL + '\n', tail.read(), ARMED, NOW))
        self.append(CON[-4:].encode() + b'\n')
        self.assertEqual(evidence.room_proof(CAL + '\n', tail.read(), ARMED, NOW)['roomPid'], 10724)

    def test_one_rotation_or_truncation_is_allowed_but_a_second_refuses(self):
        self.path.write_bytes(b'old\n')
        tail = evidence.LogTail(self.path)
        self.path.write_bytes(b'first replacement\n')
        self.assertEqual(tail.read(), 'first replacement\n')
        self.assertEqual(tail.rotations, 1)
        self.path.write_bytes(b'x\n')
        with self.assertRaisesRegex(evidence.Refused, 'rotated repeatedly'):
            tail.read()

    def test_missing_initial_log_waits_but_lost_observed_file_refuses(self):
        tail = evidence.LogTail(self.path)
        self.assertEqual(tail.read(), '')
        self.path.write_bytes(b'new\n')
        self.assertEqual(tail.read(), 'new\n')
        self.path.unlink()
        with self.assertRaisesRegex(evidence.Refused, 'disappeared'):
            tail.read()

    def test_new_bytes_are_bounded_even_when_the_old_file_was_large(self):
        self.path.write_bytes(b'x' * 1000 + b'\n')
        tail = evidence.LogTail(self.path)
        tail.LIMIT = 8
        self.append(b'123456789\n')
        with self.assertRaisesRegex(evidence.Refused, 'bound exceeded'):
            tail.read()

    def test_path_identity_cannot_be_substituted_for_the_open_handle(self):
        self.path.write_bytes(b'old\n')
        tail = evidence.LogTail(self.path)
        actual = self.path.stat()
        substituted = MockStat(actual.st_dev, actual.st_ino + 1)
        with patch.object(Path, 'stat', return_value=substituted), self.assertRaisesRegex(evidence.Refused, 'handle'):
            tail.read()


class MockStat:
    def __init__(self, device, inode):
        self.st_dev, self.st_ino = device, inode


if __name__ == '__main__':
    unittest.main()
