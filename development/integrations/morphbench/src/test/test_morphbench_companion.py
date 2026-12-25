import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import importlib.util

path = Path(__file__).resolve().parents[1] / 'main/run.py'
spec = importlib.util.spec_from_file_location('morphbench_companion', path)
companion = importlib.util.module_from_spec(spec)
spec.loader.exec_module(companion)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


class TestMorphbenchCompanion(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.tool = self.workspace / 'tool'
        self.inputs = self.workspace / 'sources'
        self.inputs.mkdir()
        self.output = self.workspace / 'observation'
        self.approval = self.workspace / 'approved.json'
        self.request_path = self.workspace / 'request.json'
        inventories = {
            companion.APP_MANIFEST: ('application', ('app/mb.py', 'launcher/mb.py')),
            companion.RUNTIME_MANIFEST: ('runtime', ('python/python.exe', 'vendor/io_scene_nifly/NiflyDLL.dll'))
        }
        for manifest, (kind, names) in inventories.items():
            inventory = {}
            for name in names:
                path = self.tool / ('launcher' if kind == 'runtime' else '') / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
                inventory[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            dump(self.tool / manifest, {'name': 'morphbench', 'kind': kind, 'schemaVersion': 1, 'files': inventory,
                                       'version': '0.8.9', 'sourceCommit': 'c' * 40, 'platform': 'win-amd64'})
        dump(self.tool / companion.SETTINGS, {'pynifly': '', 'addonDirectory': ''})
        dump(self.approval, companion.inspect_tool(self.tool))
        pins = {}
        for suffix in ('nif', 'tri'):
            path = self.inputs / ('original.' + suffix)
            path.write_bytes(suffix.encode())
            pins[suffix] = {'path': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        self.request = {'schemaVersion': 1, 'extension': companion.EXTENSION, 'operation': 'strain',
                        'inputs': pins, 'morph': '--slider=ignored', 'amount': 1, 'threshold': 0.25}

    def observe(self):
        dump(self.request_path, self.request)
        return companion.execute(self.request_path, self.output, root=self.tool, approval=self.approval,
                                 input_root=self.inputs)

    def test_copies_exact_meshes_and_preserves_raw_evidence(self):
        stdout = b'[{"shape":"body","morph":"Example","maxStrain":0.3}]\r\n'

        def mock_morphbench(root, scratch, operation, staged, arguments, timeout):
            self.assertEqual((root, operation, timeout), (self.tool, 'strain', 45))
            self.assertEqual(arguments, ['--morph=--slider=ignored', '--amount=1', '--threshold=0.25'])
            for suffix, path in staged.items():
                self.assertEqual(path, scratch / ('input.' + suffix))
                self.assertEqual(path.read_bytes(), suffix.encode())
            return 0, stdout, b''

        with patch.object(companion, '_invoke', side_effect=mock_morphbench):
            receipt = self.observe()
        self.assertEqual(receipt['status'], 'observed')
        self.assertEqual(receipt['scope'], 'offline-file-geometry')
        self.assertEqual(receipt['inputs'], self.request['inputs'])
        self.assertEqual(receipt['tool'], json.loads(self.approval.read_text(encoding='utf-8')))
        self.assertEqual((self.output / 'request.json').read_bytes(), self.request_path.read_bytes())
        self.assertEqual((self.output / 'morphbench.stdout').read_bytes(), stdout)
        self.assertEqual(receipt['evidence']['morphbench.stdout']['sha256'], hashlib.sha256(stdout).hexdigest())
        self.assertEqual(receipt['observation'][0]['maxStrain'], 0.3)

    def test_runtime_physics_returns_typed_unavailability_without_starting_tool(self):
        self.request = {'schemaVersion': 1, 'extension': companion.EXTENSION, 'operation': 'runtime-physics'}
        dump(self.request_path, self.request)
        with patch.object(companion, 'inspect_tool') as verify, patch.object(companion, '_invoke') as invoke:
            receipt = companion.execute(self.request_path, self.output)
        verify.assert_not_called()
        invoke.assert_not_called()
        self.assertEqual(receipt['status'], 'unavailable')
        self.assertEqual(receipt['scope'], 'runtime-physics')
        self.assertEqual(receipt['reasonCode'], 'runtime-physics-needs-game-evidence')
        self.assertNotIn('observation', receipt)

    def test_rejects_extra_command_or_an_input_path_outside_the_declared_root(self):
        with patch.object(companion, '_invoke') as invoke:
            self.request['command'] = 'del'
            with self.assertRaisesRegex(ValueError, 'Unsupported Morphbench operation or fields'):
                self.observe()
            del self.request['command']
            self.request['inputs']['nif']['path'] = '../outside.nif'
            with self.assertRaisesRegex(ValueError, 'Unsafe relative file path'):
                self.observe()
        invoke.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_rejects_modified_and_extra_execution_files(self):
        python = self.tool / 'launcher/python/python.exe'
        original = python.read_bytes()
        with patch.object(companion, '_invoke') as invoke:
            python.write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'approved SHA-256'):
                self.observe()
            python.write_bytes(original)
            (self.tool / 'launcher/unlisted.py').write_text('# unrelated', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'outside the approved inventories'):
                self.observe()
        invoke.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_modified_tri_refuses_without_dispatch_and_records_result(self):
        (self.inputs / 'original.tri').write_bytes(b'wrong')
        with patch.object(companion, '_invoke') as invoke:
            receipt = self.observe()
        invoke.assert_not_called()
        self.assertEqual(receipt['status'], 'unavailable')
        self.assertEqual(receipt['reasonCode'], 'input-tool-or-response-verification-failed')
        self.assertEqual(json.loads((self.output / 'receipt.json').read_text(encoding='utf-8')), receipt)

    def test_preserves_raw_output_when_json_cannot_be_used_as_observation(self):
        stdout = b'{"wrong": "expected rows"}'
        with patch.object(companion, '_invoke', return_value=(0, stdout, b'')):
            receipt = self.observe()
        self.assertEqual(receipt['status'], 'unavailable')
        self.assertNotIn('observation', receipt)
        self.assertEqual((self.output / 'morphbench.stdout').read_bytes(), stdout)


if __name__ == '__main__':
    unittest.main()
