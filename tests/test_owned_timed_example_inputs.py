"""Check that the shipped timing recipe prepares the same guarded paths as Autotest."""

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest

from skyrim_autotest import cli, config
from skyrim_autotest.qualification_run import canonical_scenario, packaged_scenario


@unittest.skipUnless(os.name == 'nt', 'The timed example pins Windows MO2 VFS paths')
class TimedExampleInputsTests(unittest.TestCase):
    def test_two_target_packets_pin_the_native_binding_and_pex(self):
        root = Path(__file__).resolve().parents[1]
        prepare = runpy.run_path(str(root / 'tools/prepare_owned_snapshot_example.py'))['prepare']
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            dll = workspace / 'AutotestTimedActionExample.dll'
            pex = workspace / 'AutotestTimedExample.pex'
            dll.write_bytes(b'MZ package recipe input only')
            pex.write_bytes(bytes.fromhex('FA57C0DE') + b' package recipe input only')
            script_hash = hashlib.sha256(pex.read_bytes()).hexdigest()
            for edition in ('se', 'vr'):
                with self.subTest(edition=edition):
                    output = workspace / edition
                    operator = config.template(edition)
                    operator['overwrite'] = str(workspace / 'overwrite')
                    prepare(dll, output, edition, timing=True, pex=pex, overwrite=operator['overwrite'])
                    fragment = json.loads((output / 'timing.config-fragment.json').read_bytes())
                    manifest = json.loads((output / 'timing.manifest.json').read_bytes())
                    self.assertEqual(fragment['native_session']['nativeBindings']['bindings'],
                                     [manifest['exports']['start']['binding']])
                    self.assertEqual(fragment['vfs_pins'], [{'path': 'Scripts/AutotestTimedExample.pex',
                                     'real': str(workspace / 'overwrite' / 'Scripts' / pex.name), 'sha256': script_hash}])
                    operator.update(fragment)
                    filename = output / 'operator.json'
                    filename.write_text(json.dumps(operator), encoding='utf-8')
                    with redirect_stdout(io.StringIO()) as stdout:
                        exit_code = cli.main(['--config', str(filename), 'config-check', '--scenario',
                                              str(output / 'timing.scenario.json')])
                    report = json.loads(stdout.getvalue())
                    self.assertEqual(exit_code, 0, report)
                    self.assertEqual(report['extensionSteps'], 4)
                    self.assertEqual(report['reservedRestarts'], 0)
                    self.assertEqual(report['testExtensionPlan']['liveAdmission'], 'pending')
                    self.assertEqual(len(report['vfsPlan']['files']), 2)

    def test_rejects_non_pex_before_creating_packet(self):
        root = Path(__file__).resolve().parents[1]
        prepare = runpy.run_path(str(root / 'tools/prepare_owned_snapshot_example.py'))['prepare']
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            dll = workspace / 'AutotestTimedActionExample.dll'
            pex = workspace / 'AutotestTimedExample.pex'
            pex.write_text('not a PEX', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Skyrim PEX'):
                prepare(dll, workspace / 'packet', 'se', timing=True, pex=pex, overwrite=workspace / 'overwrite')
            self.assertFalse((workspace / 'packet').exists())

    def test_full_cycle_packet_appends_timing_to_each_edition_variant(self):
        root = Path(__file__).resolve().parents[1]
        prepare = runpy.run_path(str(root / 'tools/prepare_owned_snapshot_example.py'))['prepare']
        with TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            dll = workspace / 'AutotestTimedActionExample.dll'
            pex = workspace / 'AutotestTimedExample.pex'
            dll.write_bytes(b'MZ package recipe input only')
            pex.write_bytes(bytes.fromhex('FA57C0DE') + b' package recipe input only')
            for edition, direct in (('se', False), ('vr', False), ('vr', True)):
                with self.subTest(edition=edition, direct=direct):
                    output = workspace / f'{edition}-{direct}'
                    prepare(dll, output, edition, timing=True, pex=pex, overwrite=workspace / 'overwrite',
                            full_cycle=True, direct_vive=direct)
                    scenario = json.loads((output / 'timing-full-cycle.scenario.json').read_bytes())
                    self.assertTrue(canonical_scenario(edition, scenario))
                    section = 'steps' if edition == 'se' else 'postSteps'
                    operations = [step['args']['operation'] for step in scenario[section][-4:]]
                    self.assertEqual(operations, ['spawn', 'measure', 'start', 'measure'])
                    scenario[section] = scenario[section][:-4]
                    self.assertEqual(scenario, packaged_scenario(edition, direct_vive=direct))

            with self.assertRaisesRegex(ValueError, 'requires --timing'):
                prepare(dll, workspace / 'plain', 'se', full_cycle=True)
            with self.assertRaisesRegex(ValueError, 'requires --timing --full-cycle --edition vr'):
                prepare(dll, workspace / 'wrong-edition', 'se', timing=True, full_cycle=True, direct_vive=True)
