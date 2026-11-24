import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import interactive
from skyrim_autotest.command_bus import BusError, CommandBus


class InteractiveFinishTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run_id = '20261124-102438-7c5a0e'
        self.runtime = self.root / 'runtime'
        self.directory = self.runtime / 'runs' / self.run_id
        self.directory.mkdir(parents=True)
        self.channel = self.root / 'channel.json'
        database = self.root / 'commands.sqlite3'
        self.channel.write_text(json.dumps({
            'schemaVersion': 1, 'database': str(database), 'tokenFile': str(self.root / 'token'),
        }), encoding='utf-8')
        self.bus = CommandBus(database, 300)
        self.settings = {'channelConfig': str(self.channel), 'maximumSeconds': 30,
                         'allowedTools': ['inspect'], 'sourceId': 'operator.actions'}
        self.session_id = 'game-' + self.run_id
        self.binding = {'provider': 'skyrim-autotest', 'conversationId': self.run_id,
                        'agentId': 'owned-game-executor'}
        self.game = {'pid': 37004, 'birth': 134399786946288766, 'path': str(self.root / 'SkyrimSE.exe')}
        self.runner = {'pid': 32168, 'birth': 134399786766944679, 'path': str(self.root / 'python.exe')}
        self.state = {
            'id': self.run_id, 'phase': 'interactive-session', 'deadline': time.time() + 30,
            'game': self.game, 'runner': self.runner, 'owned': [{'role': 'game', 'identity': self.game}],
            'gameplayBootstrap': {'completed': True},
            'configuration': {'runtime': str(self.runtime), 'game_edition': 'se',
                              'interactive_session': self.settings},
        }

    def save(self, state=None):
        (self.directory / 'state.json').write_text(
            json.dumps(self.state if state is None else state), encoding='utf-8')

    def ready(self):
        self.bus.create_session(self.session_id)
        self.bus.bind(self.session_id, self.binding)
        self.state['interactiveSession'] = {
            'sessionId': self.session_id, 'binding': self.binding, 'sourceId': 'operator.actions',
            'channelConfig': str(self.channel), 'channelIdentity': self.bus.identity(),
            'ready': True, 'maximumSeconds': 30, 'liveQualified': False, 'timeoutPolicy': 'stop',
        }
        self.save()

    def alive(self, identity):
        return identity in (self.game, self.runner)

    def test_request_targets_one_owned_run_and_deduplicates(self):
        self.ready()
        archived_state = (self.directory / 'state.json').read_bytes()
        with patch.object(interactive.native, 'alive', side_effect=self.alive):
            first = interactive.request_owner_finish(self.directory)
            again = interactive.request_owner_finish(self.directory)
        self.assertEqual(first['status'], 'queued')
        self.assertEqual(first['runId'], self.run_id)
        self.assertEqual(first['sessionId'], self.session_id)
        self.assertIs(first['duplicate'], False)
        self.assertEqual(again, {**first, 'duplicate': True})
        self.assertEqual(self.bus.status(self.session_id)['commands'], {'received': 1})
        command = self.bus.next(self.session_id, self.binding)['command']
        self.assertEqual(command['id'], first['commandId'])
        self.assertEqual(command['binding'], self.binding)
        self.assertEqual(command['sourceId'], 'operator.actions')
        self.assertEqual(command['kind'], 'text')
        self.assertEqual(json.loads(command['text']), {'schemaVersion': 1, 'operation': 'finish'})
        self.assertEqual((self.directory / 'state.json').read_bytes(), archived_state)
        self.bus.delivered(self.session_id, command['id'], command['claimId'], self.binding)
        self.bus.complete(self.session_id, command['id'], command['claimId'], self.binding,
                          {'outcome': 'owner-finished'})
        with patch.object(interactive.native, 'alive', side_effect=self.alive):
            self.assertEqual(interactive.request_owner_finish(self.directory),
                             {**first, 'status': 'owner-acknowledged', 'duplicate': True})

    def test_refuses_expired_nonowned_or_changed_channel(self):
        self.ready()
        for change, error in (
            ({'deadline': time.time() - 1}, interactive.InteractiveError),
            ({'owned': [{'role': 'game', 'identity': {**self.game, 'birth': self.game['birth'] + 1}}]},
             interactive.InteractiveError),
            ({'interactiveSession': {**self.state['interactiveSession'], 'channelIdentity': {
                **self.bus.identity(), 'channelId': '0' * 32}}}, BusError),
        ):
            with self.subTest(change=change):
                self.save({**self.state, **change})
                with patch.object(interactive.native, 'alive', side_effect=self.alive):
                    with self.assertRaises(error):
                        interactive.request_owner_finish(self.directory)
                self.assertEqual(self.bus.status(self.session_id)['commands'], {})

    def test_normal_loop_acknowledges_exact_request_before_returning_to_runner(self):
        requests, events = [], []

        def phase(name, seconds):
            self.state.update(phase=name, deadline=time.time() + seconds)
            self.save()

        def log(kind, **details):
            events.append((kind, copy.deepcopy(details)))
            if kind == 'interactive-ready':
                requests.append(interactive.request_owner_finish(self.directory))
                requests.append(interactive.request_owner_finish(self.directory))

        tool = Mock(side_effect=AssertionError('Finish must return to runner before initiating game shutdown'))
        observe = Mock()
        session = SimpleNamespace(
            state=self.state, heartbeat_failed=threading.Event(), phase=phase, save=self.save, log=log,
            dir=self.directory, tool=tool, observe_game_exit=observe,
        )
        with patch.object(interactive.native, 'alive', side_effect=self.alive):
            result = interactive.run(session, self.settings)
        first, again = requests
        self.assertEqual(first['status'], 'queued')
        self.assertEqual(again, {**first, 'duplicate': True})
        self.assertEqual(self.bus.status(self.session_id)['commands'], {'completed': 1})
        self.assertFalse(result['ready'])
        self.assertEqual(result['reason'], 'owner-finished')
        finish = result['ownerFinish']
        self.assertEqual(finish['status'], 'acknowledged')
        self.assertEqual(finish['commandId'], first['commandId'])
        self.assertTrue(finish['sourceEventId'])
        self.assertTrue(any(details.get('commandId') == finish['commandId'] and 'finish' in kind
                            for kind, details in events))
        saved = json.loads((self.directory / 'state.json').read_bytes())
        self.assertEqual(saved['interactiveSession']['ownerFinish'], finish)
        observe.assert_called_once_with('interactive-ready')
        tool.assert_not_called()
