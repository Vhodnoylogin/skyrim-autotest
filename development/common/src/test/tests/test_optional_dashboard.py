"""The only queue in these tests is a temporary on-disk installation and private DB."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import component_selection, dashboard, queue_client, runner
from skyrim_autotest.queue_client import locations as installation_locations


class OptionalDashboard(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.install = self.root / 'Launch Queue'
        self.source = self.install / 'skyrim_autotest/dashboard.py'
        self.db = self.root / 'test.sqlite3'
        self.scenario = self.root / 'scenario.json'
        self.scenario.write_bytes(b'{}')
        self.locations = self.enterContext(patch.object(queue_client, 'locations', return_value=(self.install,)))
        self.enterContext(patch.object(component_selection, 'selected', return_value=('se',)))
        self.enterContext(patch.object(runner, 'P', SimpleNamespace(value={'game_edition': 'se'})))
        self.mutex = self.enterContext(patch.object(runner.native, 'SessionMutex'))
        self.enterContext(redirect_stderr(StringIO()))
        self.launch = self.enterContext(patch.object(runner, 'run', side_effect=self.execute))
        self.turn = None

    def execute(self, *args, terminal_sink, launch_notice, **kwargs):
        self.turn = launch_notice
        if launch_notice:
            api = queue_client.require()
            self.assertEqual(api.DEFAULT_DB, self.db)
            self.assertEqual(api.require_turn(*launch_notice, 'se')['status'], 'running')
        terminal_sink(dict(result='passed', restored=True), dict(done=True, restored=True, result='passed'))

    def dispatch(self):
        stream = StringIO()
        with redirect_stdout(stream):
            code = runner.dispatch('test', self.scenario, requester='api', queue_timeout=1)
        return code, json.loads(stream.getvalue())

    def copy(self):
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(Path(dashboard.__file__).read_bytes())
        # Discovery or connection must never execute other installed modules.
        self.source.with_name('__init__.py').write_text('raise RuntimeError("unexpected package import")')

    def test_absent_dispatches_without_loading_queue_or_synthesizing_ticket(self):
        with patch.object(queue_client, 'bind', side_effect=AssertionError('no Dashboard')), \
                patch.object(sqlite3, 'connect', side_effect=AssertionError('no database')):
            self.assertEqual(queue_client.describe(), dict(installed=False, mode='direct'))
            code, answer = self.dispatch()
            self.assertEqual((code, answer['launchMode']), (0, 'direct'))
            self.assertNotIn('launchNoticeClosed', answer)
            self.assertIsNone(self.turn)
            self.mutex.assert_called_once()
            self.launch.assert_called_once()
            with self.assertRaisesRegex(ValueError, 'supplied ticket'):
                runner.dispatch('test', self.scenario, launch_notice=(self.db, 'id', 'owner'))
            self.launch.assert_called_once()

    def test_detection_does_not_touch_queue_even_when_it_is_busy(self):
        self.copy()
        lead = dashboard.await_turn('vr', 'first', 'test', database=self.db)
        original = self.db.read_bytes()
        with patch.object(queue_client, 'bind', side_effect=AssertionError('unexpected load')), \
                patch.object(sqlite3, 'connect', side_effect=AssertionError('unexpected contact')), \
                patch.object(dashboard, 'await_turn', side_effect=AssertionError('unexpected reservation')):
            info = queue_client.describe()
            self.assertEqual((info['version'], info['installed'], info['mode']), (dashboard.QUEUE_VERSION, True, 'queue'))
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(dashboard.require_turn(*lead, 'vr')['position'], 0)
        self.launch.assert_not_called()

    def test_single_binding_for_reserve_verify_close(self):
        self.copy()
        api = queue_client.bind(queue_client.detect())
        api.DEFAULT_DB = self.db
        api._busy_processes = lambda: []
        self.locations.reset_mock()
        with patch.object(queue_client, 'bind', return_value=api) as bind, \
                patch.object(api, 'await_turn', wraps=api.await_turn) as reserve:
            code, answer = self.dispatch()
        self.assertEqual((code, answer['launchMode'], answer['launchNoticeClosed']), (0, 'queue', True))
        self.locations.assert_called_once()
        bind.assert_called_once()
        reserve.assert_called_once()
        self.launch.assert_called_once()
        self.assertIsNotNone(self.turn)
        self.assertFalse(api._list(self.db))

    def test_failure_or_timeout_never_runs_directly(self):
        self.copy()
        api = queue_client.bind(queue_client.detect())
        api.DEFAULT_DB = self.db
        first = api.await_turn('vr', 'first', 'other')
        with patch.object(queue_client, 'bind', return_value=api), \
                patch.object(api.time, 'monotonic', side_effect=[0, 0, 2]):
            code, result = self.dispatch()
        self.assertEqual((code, result['code']), (2, 'queue_wait_expired'))
        self.assertEqual([row['id'] for row in api._list(self.db)], [first[1]])
        with patch.object(queue_client, 'bind', return_value=api), \
                patch.object(api, 'await_turn', side_effect=sqlite3.OperationalError('busy')), \
                self.assertRaises(sqlite3.OperationalError):
            self.dispatch()
        self.launch.assert_not_called()

    def test_broken_install_and_replaced_module_are_not_absence(self):
        self.install.mkdir()
        self.assertEqual(queue_client.describe()['mode'], 'invalid')
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            self.dispatch()
        self.copy()
        item = queue_client.detect()
        self.source.write_bytes(b'raise AssertionError("unsafe code")')
        with self.assertRaisesRegex(ValueError, 'changed'):
            queue_client.bind(item)
        with self.assertRaisesRegex(ValueError, 'Unrecognized'):
            self.dispatch()
        self.launch.assert_not_called()

    def test_source_entrypoint_without_requester_also_honors_installed_dashboard(self):
        self.copy()
        api = queue_client.bind(queue_client.detect())
        api.DEFAULT_DB = self.db
        api._busy_processes = lambda: []
        with patch.object(component_selection, 'selected', return_value=None), \
                patch.object(queue_client, 'bind', return_value=api), redirect_stdout(StringIO()) as output:
            self.assertEqual(runner.dispatch('test', self.scenario), 0)
        self.assertEqual(json.loads(output.getvalue())['launchMode'], 'queue')
        self.assertEqual(self.turn[2], 'Autotest')
        self.assertFalse(api._list(self.db))

    def test_custom_directory_must_be_absolute(self):
        with patch.dict(os.environ, {queue_client.ENV: 'relative'}):
            with self.assertRaises(ValueError):
                next(installation_locations())
