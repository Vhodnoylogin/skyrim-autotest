import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import apply_devbench_136_inventory_menu as recipe


class InventoryRecipeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name).resolve()
        self.tools = self.source / 'src/Tools.cpp'
        self.tools.parent.mkdir()
        self.before = b'#include "Tools.h"\r\n\t\tRegisterInputTool(a_registry, a_events);\r\n'
        self.tools.write_bytes(self.before)
        self.common_lib = recipe.COMMON_LIB
        context = patch.object(recipe.subprocess, 'check_output', side_effect=self.git)
        context.start()
        self.addCleanup(context.stop)

    def git(self, argv):
        command = argv[3:]
        if command == ['rev-parse', '--show-toplevel']:
            return str(self.source).encode()
        if command == ['rev-parse', 'HEAD']:
            return (recipe.DEV_BENCH if Path(argv[2]) == self.source else self.common_lib).encode()
        if command == ['show', recipe.DEV_BENCH + ':src/Tools.cpp']:
            return self.before.replace(b'\r\n', b'\n')
        self.fail(f'Unexpected Git command: {command}')

    def test_exact_external_preparation_preserves_line_endings_and_readback_hashes(self):
        review = recipe.prepare(self.source)
        self.assertFalse(review['applied'])
        self.assertEqual(self.tools.read_bytes(), self.before)
        applied = recipe.prepare(self.source, apply=True)
        self.assertTrue(applied['applied'])
        self.assertEqual(applied['stagedSha256'], review['stagedSha256'])
        for name, expected in applied['stagedSha256'].items():
            self.assertEqual(hashlib.sha256((self.source / name).read_bytes()).hexdigest(), expected)
        self.assertIn(b'#include "InventoryMenuReadback.h"\r\n', self.tools.read_bytes())
        self.assertIn(b'InventoryMenuReadback::Register(a_registry);\r\n', self.tools.read_bytes())
        with self.assertRaisesRegex(ValueError, 'differs from its exact input'):
            recipe.prepare(self.source, apply=True)

    def test_mismatched_sdk_or_modified_source_refuses_before_staging(self):
        self.common_lib = 'different'
        with self.assertRaisesRegex(ValueError, 'Exact CommonLib commit'):
            recipe.prepare(self.source, apply=True)
        self.common_lib = recipe.COMMON_LIB
        modified = self.before + b'// independent local change\r\n'
        self.tools.write_bytes(modified)
        with self.assertRaisesRegex(ValueError, 'differs from its exact input'):
            recipe.prepare(self.source, apply=True)
        self.assertEqual(self.tools.read_bytes(), modified)
        self.assertFalse((self.tools.parent / 'InventoryMenuReadback.cpp').exists())
