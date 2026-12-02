import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import asr_bridge, interactive, runner
from skyrim_autotest.command_bus import BusError, CommandBus, dispatch
from test_asr_bridge import produce_listener_final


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

    def test_finish_reads_large_local_state_and_refuses_duplicate_keys(self):
        self.ready()
        evidence = {'blob': 'a' * 140_000}
        for _ in range(10):
            evidence = {'nested': [evidence]}
        state_file = self.directory / 'state.json'
        self.save(dict(self.state, archive=evidence))
        with patch.object(interactive.native, 'alive', side_effect=self.alive):
            self.assertEqual(interactive.request_owner_finish(self.directory)['status'], 'queued')
            state_file.write_text('{"id":"duplicate",' + state_file.read_text(encoding='utf-8')[1:],
                                  encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'duplicate JSON key'):
                interactive.request_owner_finish(self.directory)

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

    def routed_fixture(self, log_event):
        self.settings['agentInput'] = {'binding': {'provider': 'codex', 'conversationId': 'owner-chat',
                                                   'agentId': 'agent'},
                                       'textSourceId': 'player.text', 'voiceSourceId': 'player.voice'}
        self.state.update(ownedWorldGeneration=1, port=9888)
        session = runner.Session.__new__(runner.Session)
        session.state, session.dir, session.lock = self.state, self.directory, threading.RLock()
        session.heartbeat_failed, session.observe_game_exit = threading.Event(), Mock()
        session.save = self.save

        def phase(name, seconds):
            self.state.update(phase=name, deadline=time.time() + seconds)
            self.save()

        def log(kind, **details):
            runner.Session.log(session, kind, **details)
            log_event(kind, details)

        session.phase, session.log = phase, log
        self.input_session = 'player-' + self.run_id
        self.agent = self.settings['agentInput']['binding']
        self.action = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect',
                       'args': {'kind': 'scene'}, 'timeoutSeconds': 2}
        return session

    def route_next(self):
        command = self.bus.next(self.input_session, self.agent)['command']
        self.bus.delivered(self.input_session, command['id'], command['claimId'], self.agent)
        self.bus.route_action(self.input_session, command['id'], command['claimId'], self.agent, self.action)
        return command

    def test_durable_text_and_final_voice_join_raw_native_observations_and_reply_receipts(self):
        sources, reads, results = [], [], []
        scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}}

        def event(kind, detail):
            if kind == 'interactive-ready':
                self.assertEqual(detail['agentInput']['sessionId'], self.input_session)
                self.bus.submit(self.input_session, 'player.text', 'first', 'text', 'private typed request')
                sources.append(self.route_next())
            if kind == 'interactive-observation-completed':
                source = sources[-1]
                state = self.bus.action_status(self.input_session, source['id'], self.agent)
                self.assertEqual(state['result']['scene'], scene)
                self.assertEqual(state['state'], 'completed')
                self.assertTrue(state['observed'])
                channel = 'response' if source['kind'] == 'text' else 'speech'
                self.bus.reply_action(self.input_session, source['id'], source['claimId'], self.agent,
                                      channel, 'private reply content')
                outbox = self.bus.outbox_next(self.input_session, channel, 'fixture-output')['item']
                self.assertIsNone(self.bus.action_status(self.input_session, source['id'], self.agent)['replies'][0]['receipt'])
                self.bus.outbox_delivered(self.input_session, outbox['id'], outbox['claimId'], 'fixture-output')
                self.bus.outbox_complete(self.input_session, outbox['id'], outbox['claimId'], 'fixture-output',
                                         {'outboxId': outbox['id'], 'commandId': source['id'], 'binding': self.agent,
                                          'receiptRef': 'fixture-output-' + source['kind']})
                self.bus.complete(self.input_session, source['id'], source['claimId'], self.agent)
                results.append(copy.deepcopy(detail))
                if len(results) == 1:
                    sources.append(self.route_next())
                else:
                    interactive.request_owner_finish(self.directory)

        session = self.routed_fixture(event)
        self.action['timeoutSeconds'] = 10
        heard = produce_listener_final(self.root, 'private final ASR')
        original_voice = json.loads(heard.read_bytes())
        client = SimpleNamespace(call=lambda operation, args: dispatch(self.bus, operation, args),
                                 submit=lambda args: dispatch(self.bus, 'submit', args))
        bridge = asr_bridge.ASRBridge(self.channel, heard, self.root / 'cursor.json', self.input_session,
                                      'player.voice', after=0, client=client)

        def endpoint(port, route, args=None, timeout=None):
            self.assertEqual(port, self.state['port'])
            if route == 'api/health':
                return {'pid': self.game['pid']}
            self.assertEqual((route, args), ('api/tool/inspect', {'kind': 'scene'}))
            reads.append(route)
            if len(reads) == 1:
                self.assertEqual(bridge.once()['forwarded'], 1)
                self.assertEqual(self.bus.status(self.input_session)['commands'], {'delivered': 1, 'received': 1})
            return scene

        with patch.object(interactive.native, 'alive', side_effect=self.alive), patch.object(runner, 'request', side_effect=endpoint):
            result = interactive.run(session, self.settings)
        self.assertEqual(result['reason'], 'owner-finished')
        self.assertEqual(len(reads), 2)
        journal = (self.directory / 'steps.jsonl').read_text(encoding='utf-8')
        rows = [json.loads(line) for line in journal.splitlines()]
        observations = [row for row in rows if row['kind'] == 'tool']
        self.assertEqual([row['interactiveActionId'] for row in observations], [row['actionId'] for row in results])
        self.assertEqual(len({row['clientRequestId'] for row in observations}), 2)
        self.assertEqual([row['port'] for row in observations], [9888, 9888])
        self.assertEqual([row['source']['digest'] for row in results], [source['digest'] for source in sources])
        self.assertEqual(sources[1]['metadata']['audioSha256'], original_voice['audioSha256'])
        end, = [row for row in rows if row['kind'] == 'interactive-route-closed']
        self.assertTrue(end['complete'])
        self.assertEqual([row['replies'][0]['receipt']['receiptRef'] for row in end['actions']],
                         ['fixture-output-text', 'fixture-output-asr.final'])
        self.assertNotIn('private', journal)

    def test_late_native_response_never_commits_an_observation(self):
        source = []
        ticks = [100.0]

        def event(kind, _):
            if kind == 'interactive-ready':
                self.bus.submit(self.input_session, 'player.text', 'slow', 'text', 'Where am I')
                source.append(self.route_next())

        session = self.routed_fixture(event)

        def endpoint(port, route, args=None, timeout=None):
            if route == 'api/health':
                return {'pid': self.game['pid']}
            ticks[0] += 3
            return {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}}

        with patch.object(interactive.native, 'alive', side_effect=self.alive), patch.object(runner, 'request', side_effect=endpoint), \
                patch.object(interactive.time, 'monotonic', side_effect=lambda: ticks[0]):
            with self.assertRaisesRegex(interactive.InteractiveError, 'returned after its deadline'):
                interactive.run(session, self.settings)
        status = self.bus.action_status(self.input_session, source[0]['id'], self.agent)
        self.assertFalse(status['observed'])
        self.assertEqual(status['state'], 'uncertain')
        journal = (self.directory / 'steps.jsonl').read_text(encoding='utf-8')
        self.assertIn('clientRequestId', journal)
        self.assertNotIn('interactive-observation-completed', journal)
