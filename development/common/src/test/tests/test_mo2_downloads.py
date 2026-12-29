"""MO2 download evidence can stop an automated close. It cannot grant a launch."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from skyrim_autotest import dashboard, mo2_downloads as channel

IDENT = {'pid': 41, 'birth': 123456789012345678, 'path': 'test/ModOrganizer.exe'}


def status(state='idle', seq=1, **extras):
    data = dict(schema=channel.SCHEMA, pid=41, birth=IDENT['birth'], updatedTickMs=10000,
                instanceId='a' * 64, serverBootId='b' * 32, state=state, seq=seq,
                closeBlocked=state != 'idle', active=0, pending=0, unknown=0, failed=0, paused=0)
    data.update(extras)
    return data


def frame(data):
    raw = json.dumps(data).encode()
    return (struct.pack('<II', len(raw), zlib.crc32(raw)) + raw).ljust(channel.PAGE, b'\0')


class ReadBarrier(unittest.TestCase):
    def test_counts_identity_freshness_and_torn_copies(self):
        def decode(**fields):
            return channel._decode(frame(status(**fields)), IDENT, 10000)
        for fields in (dict(active=1), dict(pending=2), dict(unknown=1), dict(seq=0),
                       dict(pid=42), dict(birth=5), dict(schema='bad'), dict(failed=-1),
                       dict(closeBlocked=0), dict(active=False), dict(paused=1),
                       dict(serverBootId=''), dict(instanceId='z'*64), dict(state='unknown')):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                decode(**fields)
        for stamp in (10001, 4999):
            self.assertEqual(decode(updatedTickMs=stamp)['reason'], 'stale')
        for raw in (bytes(channel.PAGE), frame(status())[:25], frame(status())[:8] + b'x' * 2039):
            with self.assertRaises(ValueError):
                channel._decode(raw, IDENT, 10000)
        self.assertEqual(decode(token='omitted'), status())
        self.assertEqual(channel.changed_key([decode()]), channel.changed_key([decode(updatedTickMs=9999)]))
        for state, counts in [('busy', dict(pending=1)), ('busy', dict(active=2, unknown=1)),
                              ('paused', dict(paused=1)), ('failed', dict(failed=1)),
                              ('unknown', dict(unknown=1)), ('settling', {})]:
            self.assertTrue(decode(state=state, closeBlocked=True, **counts)['closeBlocked'])

    def test_wait_resamples_all_transfers_and_checks_boot_sequence_and_deadline(self):
        busy = status('busy', active=1)
        rows = [busy, busy, status('busy', 2, pending=1), status('settling', 3), status('idle', 4)]
        reported = []
        with patch.object(channel, 'snapshot', side_effect=rows), patch.object(channel, 'wait') as wait:
            self.assertEqual(channel.observe(IDENT, 60, notify=reported.append), rows[-1])
            self.assertEqual(wait.call_count, 4)
            self.assertEqual(reported, [busy, *rows[2:]])
        for replacement in (status(serverBootId='f'*32), status(instanceId='d'*64), status(seq=1)):
            with patch.object(channel, 'snapshot', side_effect=[rows[2], replacement]), patch.object(channel, 'wait'):
                self.assertEqual(channel.observe(IDENT, 30)['reason'], 'session-changed')
        with patch.object(channel, 'snapshot', return_value=busy), patch.object(channel, 'wait'), \
                patch.object(channel.time, 'monotonic', side_effect=[0, .1, 1.2]):
            result = channel.observe(IDENT, 1)
            self.assertTrue(result['timedOut'])
            self.assertTrue(result['closeBlocked'])
        for reason in ('paused', 'failed', 'unknown'):
            with patch.object(channel, 'snapshot', return_value=status(reason)), patch.object(channel, 'wait') as wait:
                self.assertTrue(channel.observe(IDENT, 10)['closeBlocked'])
                wait.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows session')
    def test_subscription_race_rechecks_a_retired_generation_without_a_sleep(self):
        busy = status('busy', active=2)
        with patch.object(channel.K, 'OpenEventW', return_value=None) as opened, \
                patch.object(channel, '_read', side_effect=[status(seq=2), busy]), \
                patch.object(channel.time, 'sleep') as pause:
            channel.wait([busy], .8)
            pause.assert_not_called()
            self.assertEqual(opened.call_args.args[2], channel._name(busy) + '.' + 'b' * 32 + '.1.changed')
            channel.wait([busy], .8)
            pause.assert_called_once_with(.8)

    @unittest.skipUnless(os.name == 'nt', 'Windows session')
    def test_transient_frames_and_model_resets_cannot_unlock_a_transfer(self):
        busy = status('busy', active=1)
        reset = status('unknown', 2, unknown=1, reason='model-reset')
        with patch.object(channel, '_frame', side_effect=[bytes(channel.PAGE), frame(reset)]), \
                patch.object(channel.K, 'GetTickCount64', return_value=10000):
            self.assertEqual(channel._read(IDENT), reset)
        sequence = [busy, reset, status('busy', 3, active=2), status('settling', 4), status(seq=5)]
        with patch.object(channel, 'snapshot', side_effect=sequence), patch.object(channel, 'wait') as wait:
            self.assertEqual(channel.observe(IDENT, 60), sequence[-1])
            self.assertEqual(wait.call_count, 4)
        with patch.object(channel, 'snapshot', return_value=reset), patch.object(channel, 'wait') as wait, \
                patch.object(channel.time, 'monotonic', side_effect=[0, .1, .1, 1.2, 1.2]):
            self.assertEqual(channel.observe(IDENT, 60), reset)
            wait.assert_called_once_with([reset], 1.0)

    @unittest.skipUnless(os.name == 'nt', 'Windows session')
    def test_missing_stale_or_reused_process_does_not_allow_close(self):
        for raw, reason in ((None, 'unavailable'), (bytes(channel.PAGE), 'invalid')):
            with patch.object(channel.native, 'alive', return_value=True), patch.object(channel, '_frame', return_value=raw):
                self.assertEqual(channel.snapshot(IDENT)['reason'], reason)
        with patch.object(channel.native, 'alive', side_effect=[True, False]), \
                patch.object(channel, '_frame', return_value=frame(status())):
            self.assertEqual(channel.snapshot(IDENT)['reason'], 'identity')
        with patch.object(channel, '_frame') as reader:
            self.assertTrue(channel.snapshot(dict(IDENT, path='other.exe'))['closeBlocked'])
            reader.assert_not_called()

    def test_observation_alone_never_reserves_or_grants_launch(self):
        for state in ('idle', 'busy', 'unknown'):
            buffer = io.StringIO()
            with redirect_stdout(buffer), patch.object(channel, 'for_pid', return_value=status(state)), \
                    patch.object(dashboard, '_connect') as db:
                code = dashboard.main(['downloads', '--pid', '41', '--timeout', '12'])
            self.assertEqual(code, int(state != 'idle'))
            self.assertIs(json.loads(buffer.getvalue())['canLaunch'], False)
            db.assert_not_called()

    def test_even_idle_mo2_blocks_acquire_and_release(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(dashboard, 'exclusive_session'), \
                patch.object(dashboard, '_busy_processes') as busy, \
                patch.object(channel, 'current', return_value=[status()]):
            db = Path(folder) / 'board'
            def short(action, **fields):
                return dashboard.short_call(db, action, token='a'*32, **fields)
            short('request', edition='vr', requester='test', build='test')
            busy.return_value = ['ModOrganizer.exe (41)']
            blocked = short('acquire')
            self.assertEqual(blocked['mo2Downloads'][0]['state'], 'idle')
            self.assertIs(blocked['canLaunch'], False)
            busy.return_value = []
            self.assertTrue(short('acquire')['canLaunch'])
            busy.return_value = ['ModOrganizer.exe (41)']
            self.assertEqual(short('release', restored=True)['status'], 'acquired')
            busy.return_value = []
            self.assertEqual(short('release', restored=True)['status'], 'closed')
