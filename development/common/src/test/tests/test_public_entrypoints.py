"""Public setup, FIFO and live command contracts without a game or microphone."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import agent_action, cli, command_bus, component_selection, config, connection, dashboard
from skyrim_autotest.storage import read_json


class ExternalFiles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stderr(StringIO()))
        self.enterContext(redirect_stdout(StringIO()))


class PortableSetup(ExternalFiles):
    def setUp(self):
        super().setUp()
        mo2 = self.root / 'Mod Organizer'
        self.settings = self.root / 'settings'
        self.options = ['--edition', 'se', '--mo2', str(mo2), '--directory', str(self.settings),
                        '--runtime', str(self.root / 'runs')]
        paths = {'ModOrganizer.ini': '[General]\ngamePath=' + str(self.root / 'game') +
                 '\nselected_profile=@ByteArray(Test Stand)\n[Plugins]\nMO2%20ApI%20Bridge\\port=8938\n',
                 'plugins/mo2aibridge/__init__.py': '', 'profiles/Test Stand/modlist.txt': '-Inactive\n+Provider\n',
                 'mods/Provider/SKSE/Plugins/devbench.dll': 'fixture',
                 'mods/Provider/SKSE/Plugins/devbench/config.json': '{"alwaysActive":false, "other":42}'}
        for name, body in paths.items():
            file = mo2 / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(body, encoding='utf-8')
        self.mo2 = mo2
        self.enterContext(patch.object(connection.profile_inputs, 'launch_files'))

    def test_basic_vr_and_se_templates_require_only_the_common_transport(self):
        for edition in ('vr', 'se'):
            with self.subTest(edition=edition):
                template = config.template(edition)
                self.assertEqual(template['required_mods'], ['DevBench'])
                template.pop('required_mods')
                template.update(runtime=str(self.root / edition))
                self.assertEqual(config.configure(template, self.root)['required_mods'], ['DevBench'])

    def test_script_prepares_a_copy_without_touching_the_profile_or_overwriting_settings(self):
        before = {f: f.read_bytes() for f in self.mo2.rglob('*') if f.is_file()}
        self.assertEqual(connection.main(self.options), 0)
        cfg = read_json(self.settings / 'config.json')
        self.assertEqual((cfg['bridge_port'], cfg['required_mods'], cfg['se_shutdown']),
                         (8938, ['Provider'], 'main-menu-v1'))
        self.assertEqual(read_json(self.settings / 'prepared-devbench-config.json'), {'alwaysActive': True, 'other': 42})
        self.assertNotIn('interactive_session', cfg)
        self.assertFalse((self.settings / 'channel.json').exists())
        with self.assertRaisesRegex(ValueError, 'Existing settings'):
            connection.main(self.options)
        self.assertEqual(before, {f: f.read_bytes() for f in self.mo2.rglob('*') if f.is_file()})

    def test_agent_channel_paths_survive_staging(self):
        self.assertEqual(connection.main([*self.options, '--mode', 'agent']), 0)
        hold = read_json(self.settings / 'config.json')['interactive_session']
        self.assertNotIn('agentInput', hold)
        self.assertNotIn('driver', hold['allowedTools'])
        channel = command_bus.load_config(hold['channelConfig'])
        for key in ('database', 'tokenFile'):
            self.assertEqual(Path(channel[key]).parent, self.settings)
            self.assertTrue(Path(channel[key]).is_file())

    def test_assist_is_explicit_and_bounded_without_any_audio_defaults(self):
        with patch.object(component_selection, 'selected', return_value=('se',)):
            with patch.object(connection, 'discover', side_effect=AssertionError('MO2 discovery')):
                self.assertEqual(cli.main(['connect', *self.options, '--mode', 'assist']), 2)
                self.assertEqual(cli.main(['connect', *self.options, '--mode', 'script', '--agent', 'a']), 2)
                self.assertEqual(cli.main(['polygon']), 0)
                self.assertFalse(self.settings.exists())
            args = ['connect', *self.options, '--mode', 'assist', '--agent', 'model', '--conversation', 'chat']
            self.assertEqual(cli.main(args), 0)
            base = read_json(self.settings / 'config.json')
            hold = base['interactive_session']
            self.assertEqual(hold['allowedTools'], ['inspect'])
            self.assertEqual(hold['agentInput'], dict(binding=dict(agentId='model', conversationId='chat',
                                                                    provider='local'),
                                                     textSourceId='player.text', voiceSourceId='player.voice'))
            self.assertNotIn('native_session', base)
            self.assertNotIn('manageCommandEndpoint', hold)
            self.assertTrue(Path(command_bus.load_config(hold['channelConfig'])['database']).is_file())
            self.assertEqual(config.configure(base)['interactive_session'], hold)
            with self.assertRaisesRegex(config.ConfigurationError, 'semi-test'):
                config.configure(dict(base, interactive_session=dict(hold, ownerScene={})))
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(cli.main(['--help']), 0)
            message = ''.join(output.getvalue().split())
            self.assertIn('finish-interactive', message)
            self.assertNotIn('owner-speech', message)
            self.assertIn('polygon', message)

    def test_no_ambiguous_provider_selection(self):
        (self.mo2 / 'profiles/Test Stand/modlist.txt').write_text('-Provider\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'exactly one DevBench'):
            connection.main(self.options)
        self.assertFalse(self.settings.exists())


class DashboardTests(ExternalFiles):
    def test_timeout_withdraws_only_the_waiter_across_editions(self):
        db = self.root / 'board.sqlite3'
        with patch.object(dashboard, 'DEFAULT_DB', db):
            active = dashboard.await_turn('se', 'first', 'test')
            with self.assertRaises(dashboard.LaunchQueued):
                dashboard.await_turn('vr', 'second', 'test', timeout=0)
            self.assertEqual([item['id'] for item in dashboard.operate(db, 'list')['notices']], [active[1]])
            self.assertEqual(dashboard.require_turn(*active, 'se')['edition'], 'se')

    def test_next_is_admitted_only_after_closure(self):
        db = self.root / 'board.sqlite3'
        with patch.object(dashboard, 'DEFAULT_DB', db), patch.object(dashboard, 'exclusive_session', nullcontext):
            _, first, requester = dashboard.await_turn('vr', 'first', 'test')

            def finish(_):
                rows = dashboard.operate(db, 'list')['notices']
                self.assertEqual([x['status'] for x in rows], ['ready', 'queued'])
                dashboard.operate(db, 'close', id=first, requester=requester)

            with patch.object(dashboard.time, 'sleep', side_effect=finish) as wait:
                next_notice = dashboard.await_turn('se', 'second', 'test')
            wait.assert_called_once()
            self.assertEqual(dashboard.require_turn(*next_notice, 'se')['requester'], 'second')


class LiveAction(ExternalFiles):
    def setUp(self):
        super().setUp()
        path = self.root / 'channel.json'
        command_bus.initialize(path)
        channel = command_bus.load_config(path)
        self.bus = command_bus.CommandBus(channel['database'], channel['claimTimeoutSeconds'])
        self.bus.create_session('session')
        binding = dict(provider='local', conversationId='loop', agentId='test')
        self.bus.bind('session', binding)
        self.target = dict(sessionId='session', sourceId='operator.actions', channelIdentity=self.bus.identity(),
                           binding=binding)
        self.hold = dict(allowedTools=['inspect', 'platform'])
        state = dict(id='run', configuration=dict(game_edition='vr', interactive_session=self.hold),
                     driverBackend='file', inputBackend='driver')
        self.scene = dict(schemaVersion=1, operation='tool', tool='inspect', args=dict(kind='scene'), timeoutSeconds=5)
        self.enterContext(patch.object(agent_action, '_active_owner_hold',
                                       return_value=(state, self.target, channel, None, None)))

    def test_duplicate_ids_never_queue_a_second_action(self):
        first = agent_action.act(self.root, 'one', self.scene, 0)
        repeat = agent_action.act(self.root, 'one', dict(reversed(list(self.scene.items()))), 0)
        self.assertEqual(first['commandId'], repeat['commandId'])
        self.assertTrue(repeat['duplicate'])
        with self.assertRaises(command_bus.BusError):
            agent_action.act(self.root, 'one', dict(self.scene, args=dict(kind='player')), 0)
        self.assertEqual(self.bus.status('session')['commands'], {'received': 1})

    def test_mismatched_channel_and_paired_routes_do_not_submit(self):
        with patch.dict(self.target, channelIdentity={}):
            with self.assertRaises(ValueError):
                agent_action.act(self.root, 'stale', self.scene, 0)
        with patch.dict(self.hold, agentInput={}):
            with self.assertRaisesRegex(ValueError, 'Player chat'):
                agent_action.act(self.root, 'bypass', self.scene, 0)
        self.assertEqual(self.bus.status('session')['commands'], {})

    def test_world_observation_requires_its_own_pinned_provider(self):
        hand = dict(action='move-vive-hand', hand='right', offsetMetres=[.08, .04, 0], durationMs=450, observeWorld=True)
        request = dict(self.scene, tool='platform', timeoutSeconds=25,
                       args=dict(operation='controller.perform', request=hand))
        with self.assertRaisesRegex(ValueError, 'pinned World Observer'):
            agent_action.act(self.root, 'unbound', request, 0)
        self.assertEqual(self.bus.status('session')['commands'], {})
