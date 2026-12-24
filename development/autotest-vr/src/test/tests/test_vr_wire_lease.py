"""The native file lease must obey the same absolute bound as the executor."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import hardware, runner


class VRWireLeaseTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / 'frame.txt'
        self.now = 10_000
        self.enterContext(patch.object(hardware, 'PATH', self.path))
        self.enterContext(patch.object(hardware, '_SEQUENCES', {}))
        self.enterContext(patch.object(hardware, 'tick_ms', side_effect=lambda: self.now))

    def read_wire(self):
        parts = self.path.read_text(encoding='ascii').split()
        self.assertEqual(parts[:2], ['SKYRIM_AUTOTEST', '2'])
        return {'owner': parts[2], 'sequence': int(parts[3]), 'start': int(parts[4]),
                'lease': int(parts[5]), 'command': parts[6], 'rightPressed': int(parts[40])}

    @staticmethod
    def active_frame():
        frame = hardware.neutral()
        frame['right']['controller']['pressed'] = 4
        return frame

    def session(self):
        return runner.Session(self.path.parent, {'id': 'vr-wire-lease', 'owned': [],
                                                 'inputBackend': 'driver', 'driverBackend': 'file'})

    def test_short_lease_is_encoded_in_wire_and_in_ack_bound_receipt(self):
        frame = self.active_frame()
        receipt = hardware.publish(frame, hold_until_tick_ms=10_125)
        wire = self.read_wire()
        self.assertEqual((10_000, 125, 4), (wire['start'], wire['lease'], wire['rightPressed']))
        self.assertEqual((10_000, 10_125), (receipt['publishedTickMs'], receipt['expiresTickMs']))
        self.assertEqual(receipt['sequence'], wire['sequence'])
        self.assertEqual(receipt['command'], wire['command'])
        self.assertEqual(frame['_publication'], receipt)

    def test_refresh_never_extends_the_absolute_lease(self):
        frame = self.active_frame()
        command = None
        previous_sequence = 0
        for now, expiry in ((10_000, 15_000), (14_000, 19_000), (19_999, 20_000)):
            with self.subTest(now=now):
                self.now = now
                receipt = hardware.publish(frame, hold_until_tick_ms=20_000)
                wire = self.read_wire()
                self.assertEqual(expiry, receipt['expiresTickMs'])
                self.assertEqual(expiry, wire['start'] + wire['lease'])
                self.assertGreater(receipt['sequence'], previous_sequence)
                previous_sequence = receipt['sequence']
                if command is None:
                    command = receipt['command']
                self.assertEqual(command, receipt['command'])

    def test_elapsed_bound_refuses_to_overwrite_or_renew_an_existing_frame(self):
        active = self.active_frame()
        hardware.publish(active, hold_until_tick_ms=10_100)
        previous = self.path.read_bytes()
        for now in (10_100, 10_175):
            with self.subTest(now=now):
                self.now = now
                late = self.active_frame()
                with self.assertRaises(hardware.LeaseElapsed):
                    hardware.publish(late, hold_until_tick_ms=10_100)
                self.assertEqual(previous, self.path.read_bytes())
                self.assertNotIn('_publication', late)

    def test_session_short_hold_has_no_late_wire_ttl_without_a_heartbeat(self):
        session = self.session()
        result = session.driver_tool({'action': 'publish', 'frame': self.active_frame(), 'holdSeconds': .125})
        wire = self.read_wire()
        self.assertEqual(125, wire['lease'])
        self.assertEqual(10_125, wire['start'] + wire['lease'])
        self.assertEqual(10_125, result['publication']['expiresTickMs'])
        self.assertEqual(10_125, session.state['hardwareHoldUntilTickMs'])

    def test_routed_driver_checks_deadline_at_dispatch_and_caps_the_native_lease(self):
        session = self.session()
        request = {'action': 'publish', 'frame': self.active_frame(), 'holdSeconds': 3}
        with patch.object(runner.time, 'monotonic', return_value=10):
            self.assertEqual(10_125, session.tool('driver', request, deadline=10.125)['publication']['expiresTickMs'])
            previous = self.path.read_bytes()
            with self.assertRaisesRegex(TimeoutError, 'expired under the input lock'):
                session.tool('driver', request, deadline=10)
            self.assertEqual(previous, self.path.read_bytes())
        self.assertEqual(125, self.read_wire()['lease'])

    def test_session_heartbeat_renews_only_to_deadline_then_publishes_neutral(self):
        session = self.session()
        receipt = session.driver_tool({'action': 'publish', 'frame': self.active_frame(), 'holdSeconds': 10})
        original = receipt['publication']
        for now, lease, pressed in ((14_000, 5000, 4), (19_994, 6, 4), (20_000, 5000, 0)):
            with self.subTest(now=now):
                self.now = now
                session.finished = Mock()
                session.finished.wait.side_effect = [False, True]
                with patch.object(session, 'discover'):
                    session.heartbeat()
                self.assertFalse(session.heartbeat_failed.is_set(), session.heartbeat_error)
                wire = self.read_wire()
                self.assertEqual((now, lease, pressed), (wire['start'], wire['lease'], wire['rightPressed']))
                self.assertEqual(original['owner'], wire['owner'])
                if pressed:
                    self.assertEqual(original['command'], wire['command'])
                else:
                    self.assertNotEqual(original['command'], wire['command'])
