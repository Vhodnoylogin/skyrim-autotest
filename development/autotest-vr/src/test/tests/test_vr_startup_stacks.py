"""Offline samples. No debugger is run by these tests."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from skyrim_autotest import config
from skyrim_autotest import vr_startup_stacks as stacks


OUTPUT = b"""ignored C:\\Users\\owner\\path\\symbols.pdb
AUTOTEST_WAIT_BEGIN
.  0  Id: 7548.2db0 Suspend: 0 Teb: 00000000\x601234abcd Unfrozen
 # Child-SP          RetAddr               Call Site
00 0000002e\x60a54de7a8 00007ff8\x60ad0bab53     ntdll!ZwDelayExecution+0x14
01 0000002e\x60a54de7b0 00007ff8\x60ad0baa21     sksevr_1_4_15+0x95113
02 0000002e\x60a54deab0 00007ff8\x60ad0baa21     0xdeadbeef
03 0000002e\x60a54decc8 00007ff8\x60ad0baa21     C:\\private\\bad!call
AUTOTEST_WAIT_END
"""


class StartupStacksTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.directory = root / 'my-run'
        self.directory.mkdir()
        def pin(name):
            path = root / name
            raw = name.encode('ascii')
            path.write_bytes(raw)
            return dict(path=str(path), sha256=sha256(raw).hexdigest())

        exe = pin('cdb.exe')
        self.pins = dict(provider='cdb', executable=exe['path'], sha256=exe['sha256'],
                         supportFiles=[pin('dbgeng.dll'), pin('dbghelp.dll')], maximumAttachSeconds=6)
        self.game = dict(pid=0x7548, birth=13400001010, path=str(root / 'SkyrimVR.exe'))
        self.state = dict(id=self.directory.name, game=deepcopy(self.game), driverBackend='file',
                          phase='wait-devbench', configuration=dict(game_edition='vr', game=str(root),
                          vr_startup_stacks=self.pins), owned=[dict(role='game', identity=deepcopy(self.game))],
                          launchLineage=dict(runId=self.directory.name, status='admitted',
                               certificate=dict(finalNative=dict(game=deepcopy(self.game)), noRestartOrReplay=True)))

    def test_select_only_valid_call_sites_without_an_address_or_source_path(self):
        self.assertEqual(stacks._sites(OUTPUT, 0x7548, 0x2db0),
                         ['ntdll!ZwDelayExecution+0x14', 'sksevr_1_4_15+0x95113', '?', '?'])
        for output in (OUTPUT[:190], OUTPUT + OUTPUT, OUTPUT.replace(b'7548', b'1111'),
                       OUTPUT.replace(b'2db0', b'ffff'), OUTPUT.replace(b'Suspend: 0', b'Suspend: 1'),
                       OUTPUT.replace(b'\n01 ', b'\n0a '), OUTPUT + b' ' * 2_097_152):
            self.assertEqual(stacks._sites(output, 0x7548, 0x2db0), [])

    def test_disallow_unpinned_or_concurrent_debuggers(self):
        for key in ('se', 'vr'):
            value = config.template(key)
            if key == 'vr':
                value['crash_capture'] = self.pins
            with self.assertRaisesRegex(config.ConfigurationError, 'Startup stacks require'):
                config.configure(dict(value, vr_startup_stacks=self.pins))
        for value in (None, {}, dict(self.pins, command='other'), dict(self.pins, maximumAttachSeconds=16)):
            with self.assertRaises(ValueError):
                stacks.policy(value)
        self.assertEqual(stacks.policy(self.pins), self.pins)
        Path(self.pins['supportFiles'][0]['path']).write_bytes(b'changed')
        with self.assertRaisesRegex(RuntimeError, 'pin changed'):
            stacks.policy(self.pins)

    def sample(self, current=lambda: True):
        return stacks.observe(self.state, self.game, 'my-run', 0x2db0, self.directory, current)

    def simulate(self, status='running'):
        handle = MagicMock()
        handle.__enter__.return_value.snapshot.return_value = {'status': status}
        capture = patch.object(stacks.process_exit, 'capture', return_value=handle)
        proc = patch.object(stacks.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=OUTPUT))
        flag = patch.object(stacks.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True)
        for mock in (capture, proc, flag):
            self.addCleanup(mock.stop)
        flag.start()
        capture.start()
        return proc.start()

    def test_recheck_binding_and_noninvasive_fixed_command(self):
        proc = self.simulate()
        self.assertEqual(self.sample()['status'], 'observed')
        argv = proc.call_args.args[0]
        for item in ('-pvr', '-sins', '-netsyms:no', '-noshell', '-nosqm'):
            self.assertIn(item, argv)
        self.assertEqual(argv[argv.index('-p')+1], str(self.game['pid']))
        self.assertEqual(argv[-1], '~~[0x2db0]s;.echo AUTOTEST_WAIT_BEGIN;~.;kn 0x20;.echo AUTOTEST_WAIT_END;q')
        self.assertEqual(proc.call_args.kwargs['timeout'], 6)
        self.assertFalse(proc.call_args.kwargs.get('shell'))
        current = iter((True, False))
        self.assertEqual(self.sample(lambda: next(current)), {'status': 'binding-changed'})
        proc.side_effect = stacks.subprocess.TimeoutExpired(argv, 6)
        self.assertEqual(self.sample(), {'status': 'timeout'})
        self.assertEqual(proc.call_count, 3)

    def test_no_command_after_target_phase_or_lineage_changes(self):
        proc = self.simulate()
        initial = self.state
        for values in (dict(port=8080), dict(done=True), dict(id='other'), dict(driverBackend='hardware'),
                       dict(game=dict(self.game, birth=3)), dict(phase='scenario'), dict(launchLineage={}),
                       dict(owned=[]), dict(owned=initial['owned'] * 2)):
            self.state = dict(initial, **values)
            self.assertEqual(self.sample(), {'status': 'outside-scope'})
        self.state = initial
        self.assertEqual(self.sample(lambda: False), {'status': 'outside-scope'})
        proc.assert_not_called()

    def test_unknown_process_does_not_start_a_debugger(self):
        proc = self.simulate('unavailable')
        self.assertEqual(self.sample(), {'status': 'outside-scope'})
        proc.assert_not_called()
