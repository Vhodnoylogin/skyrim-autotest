import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import apply_devbench_136_hit_witness as recipe


class HitWitnessRecipeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='hit-witness-recipe-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / 'source'
        self.owned = self.root / 'owned'
        (self.source / 'src').mkdir(parents=True)
        (self.owned / 'native/devbench').mkdir(parents=True)
        self.before = {
            'Tools.cpp': b'#include "Tools.h"\r\n\t\tRegisterInputTool(a_registry, a_events);\r\n',
            'main.cpp': b'#include "GameEvents.h"\r\n'
                        b'\tvoid OnMessage(SKSE::MessagingInterface::Message* a_msg)\r\n\t{\r\n'
                        b'\t\tif (!a_msg)\r\n\t\t\treturn;\r\n\t}\r\n',
        }
        for name, data in self.before.items(): (self.source / 'src' / name).write_bytes(data)
        for name in recipe.PAYLOADS:
            (self.owned / 'native/devbench' / name).write_bytes(('// owned fixture ' + name + '\n').encode())
        self.commits = {'.': recipe.DEV_BENCH, **recipe.SUBMODULES}
        self.remote = 'https://github.com/alandtse/devbench.git'
        for mocked in (patch.object(recipe, 'ROOT', self.owned),
                       patch.object(recipe.subprocess, 'check_output', side_effect=self.git)):
            mocked.start()
            self.addCleanup(mocked.stop)

    def git(self, argv, **kwargs):
        directory, command = Path(argv[2]), argv[3:]
        if command == ['rev-parse', '--show-toplevel']: return str(self.source).encode()
        if command == ['remote', 'get-url', 'origin']: return self.remote.encode()
        if command == ['rev-parse', 'HEAD']:
            relative = directory.relative_to(self.source).as_posix()
            return self.commits[relative].encode()
        if command[0] == 'show':
            return self.before[command[1].split(':src/')[1]].replace(b'\r\n', b'\n')
        self.fail('Unexpected Git command: ' + repr(argv))

    def assert_originals(self):
        for name, data in self.before.items():
            self.assertEqual((self.source / 'src' / name).read_bytes(), data)

    def test_review_is_read_only_with_exact_preimages_and_payload_hashes(self):
        source, inputs, outputs, receipt, result = recipe.prepare(self.source)
        self.assertEqual(source, self.source)
        self.assertEqual(len(inputs), 2)
        self.assertEqual(len(outputs), 5)
        self.assertFalse(receipt.exists())
        self.assert_originals()
        for path, data in outputs.items():
            self.assertEqual(result['stagedSha256'][str(path.relative_to(source))],
                             hashlib.sha256(data).hexdigest())
            if path not in inputs: self.assertFalse(path.exists())
        self.assertFalse(result['gameValidated'])
        self.assertFalse(result['installedFilesChanged'])
        self.assertFalse(result['buildPerformed'])

    @unittest.skipUnless(os.name == 'nt', 'Application requires Windows exclusive file handles')
    def test_apply_preserves_crlf_verifies_every_hash_and_forbids_replay(self):
        result = recipe.apply(self.source)
        self.assertTrue(result['applied'])
        self.assertTrue(result['completed'])
        self.assertEqual([row['state'] for row in result['operations']], ['verified'] * 5)
        for relative, expected in result['stagedSha256'].items():
            self.assertEqual(hashlib.sha256((self.source / relative).read_bytes()).hexdigest(), expected)
        tools = (self.source / 'src/Tools.cpp').read_bytes()
        main = (self.source / 'src/main.cpp').read_bytes()
        self.assertIn(b'EngineHitWitness::Register(a_registry);\r\n', tools)
        self.assertEqual(main.count(b'dvb::EngineHitWitness::OnMessage(a_msg);'), 1)
        self.assertIn(b'if (!a_msg)\r\n\t\t\treturn;\r\n\t\tdvb::EngineHitWitness::OnMessage(a_msg);', main)
        self.assertNotIn(b'\n', main.replace(b'\r\n', b''))
        with self.assertRaisesRegex(ValueError, 'differs from its exact pinned input'):
            recipe.apply(self.source)

    def test_modified_translation_unit_fails_before_any_staging(self):
        main = self.source / 'src/main.cpp'
        modified = self.before['main.cpp'] + b'// foreign change\r\n'
        main.write_bytes(modified)
        with self.assertRaisesRegex(ValueError, 'main.cpp differs from its exact pinned input'):
            recipe.prepare(self.source)
        self.assertEqual(main.read_bytes(), modified)
        self.assertEqual((self.source / 'src/Tools.cpp').read_bytes(), self.before['Tools.cpp'])
        self.assertFalse((self.source / 'src/EngineHitWitness.cpp').exists())

    def test_changed_commit_or_remote_fails_without_writes(self):
        for relative in self.commits:
            with self.subTest(checkout=relative):
                previous = self.commits[relative]
                self.commits[relative] = 'foreign-commit'
                with self.assertRaisesRegex(ValueError, 'Exact pinned source commit'):
                    recipe.prepare(self.source)
                self.commits[relative] = previous
        self.remote = 'https://example.invalid/foreign.git'
        with self.assertRaisesRegex(ValueError, 'Unexpected official DevBench remote'):
            recipe.prepare(self.source)
        self.assert_originals()

    def test_existing_payload_or_receipt_is_never_overwritten(self):
        for path in (self.source / 'src/EngineHitWitness.h', self.root / 'hit-witness-staging.json'):
            with self.subTest(path=path.name):
                path.write_bytes(b'foreign evidence')
                with self.assertRaisesRegex(ValueError, 'already exists'):
                    recipe.prepare(self.source)
                self.assertEqual(path.read_bytes(), b'foreign evidence')
                path.unlink()
        self.assert_originals()

    def test_missing_owned_payload_and_ambiguous_seams_fail_before_writes(self):
        payload = self.owned / 'native/devbench/EngineHitWitness.cpp'
        payload.unlink()
        with self.assertRaisesRegex(ValueError, 'Owned hit-witness source unavailable'):
            recipe.prepare(self.source)
        self.assert_originals()
        duplicated = self.before['Tools.cpp'] * 2
        with self.assertRaisesRegex(ValueError, 'unavailable or ambiguous'):
            recipe._patch(duplicated, duplicated, recipe.TOOLS_EDITS, 'Tools.cpp')

    def test_mixed_and_bare_cr_line_endings_fail(self):
        for data in (b'#include "Tools.h"\r\ntext\n', b'#include "Tools.h"\rtext\n'):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'line endings'):
                recipe._patch(data, data, recipe.TOOLS_EDITS, 'Tools.cpp')

    @unittest.skipUnless(os.name == 'nt', 'Application requires Windows exclusive file handles')
    def test_failed_application_restores_original_tus_and_retains_failure_receipt(self):
        write_checked = recipe.safety.write_checked
        injected = False
        def fail_once(path, stream, expected, data):
            nonlocal injected
            write_checked(path, stream, expected, data)
            if path.name == 'main.cpp' and not injected:
                injected = True
                raise OSError('injected staging failure after main write')
        with patch.object(recipe.safety, 'write_checked', side_effect=fail_once):
            with self.assertRaisesRegex(OSError, 'injected staging failure'):
                recipe.apply(self.source)
        self.assert_originals()
        receipt = json.loads((self.root / 'hit-witness-staging.json').read_text())
        self.assertFalse(receipt['completed'])
        self.assertEqual(receipt['errorType'], 'OSError')
        self.assertEqual({row['state'] for row in receipt['rollback']}, {'restored-original'})
        self.assertTrue((self.source / 'src/EngineHitWitness.cpp').exists())


if __name__ == '__main__':
    unittest.main()
