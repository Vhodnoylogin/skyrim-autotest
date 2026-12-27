"""Exercise trusted source selection, runtime separation and collision handling."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import adapter_contract, component_selection, legacy_adapters as adapters
from tools.prepare_adapter import descriptor, prepare


class PrivatePlugins(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = self.root / 'demo'
        self.output = self.root / 'runner'
        (self.source / 'adapter').mkdir(parents=True)
        self.entry = self.source / 'plugin.py'
        self.script = self.source / 'adapter' / 'demo_reader.py'
        self.script.write_text('READS = {"demo.pose"}\n', encoding='utf-8')
        for cache in (adapters.plugins, adapters.selectors, adapters.optional):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def plugin(self, **changes):
        spec = dict(id='demo', modules=['demo_reader'])
        spec.update(changes)
        self.entry.write_text(f'PLUGIN = {spec!r}\nraise RuntimeError("no import during build")', encoding='utf-8')
        return {'demo': self.source}

    def test_assembly_never_executes_sources_or_copies_undeclared_files(self):
        (self.source / 'adapter' / 'other.py').write_text('invalid python!', encoding='utf-8')
        pins = prepare(self.output, self.plugin())
        package = self.output / 'skyrim_autotest'
        self.assertEqual(set(pins), {'_test_demo.py', 'demo_reader.py', '_adapter_index.py'})
        self.assertEqual(pins, json.loads((self.output / 'test-sources.json').read_bytes()))
        self.assertFalse((package / 'other.py').exists())
        for name, pin in pins.items():
            self.assertEqual(pin['sha256'], hashlib.sha256((package / name).read_bytes()).hexdigest())

    def test_literal_descriptors_only(self):
        for fields in ({'id': '../demo'}, {'modules': ['..']}, {'modules': ['a', 'a']}, {'requires': ['demo']}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.plugin(**fields)
                descriptor(self.source)
        self.entry.write_text('PLUGIN = dict(id="demo", modules=[])', encoding='utf-8')
        with self.assertRaises(ValueError):
            descriptor(self.source)

    def test_no_partial_output_on_collision_or_missing_dependency(self):
        (self.source / 'adapter' / 'config.py').write_bytes(self.script.read_bytes())
        for fields in ({'modules': ['config']}, {'requires': ['unselected']}, {'id': 'other'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                prepare(self.output, self.plugin(**fields))
            self.assertFalse(self.output.exists())

    def test_delivered_components_cannot_enable_developer_adapters(self):
        index = SimpleNamespace(PLUGINS=('_test_demo',))
        with patch.dict(sys.modules, {'skyrim_autotest._adapter_index': index}), \
                patch.object(component_selection, 'selected', return_value=('se',)), \
                patch.object(adapters, 'import_module', side_effect=AssertionError):
            self.assertEqual(adapters.plugins(), ())

    def test_private_tool_cannot_fall_through_to_devbench(self):
        with patch.object(adapters, 'plugins', return_value=()):
            self.assertIsNone(adapters.tool('inspect'))
            for name in ('native14', 'test.demo'):
                with self.assertRaisesRegex(ValueError, 'private test plugin'):
                    adapters.tool(name)

    def test_core_routes_and_session_identity_cannot_be_shadowed(self):
        reader = SimpleNamespace(READS={'inventory.quantity'}, ACTIONS=set())
        for attributes in ({'SELECTORS': {'observation': [reader]}}, {'CONFIG': 'runtime'},
                           {'NATIVE_KEYS': {'sourceId'}}, {'TOOL': 'platform'}, {'TOOL': 'test.demo'}):
            p = SimpleNamespace(PLUGIN={'id': 'demo'}, **attributes)
            with self.subTest(keys=list(attributes)), self.assertRaises(ValueError):
                adapter_contract.validate(['_test_demo'], [p])

    def test_private_read_conflict_cannot_be_resolved_by_import_order(self):
        reader = SimpleNamespace(READS={'demo.pose'}, ACTIONS=set())
        p = SimpleNamespace(SELECTORS={'observation': [reader]})
        with patch.object(adapters, 'plugins', return_value=(p, p)), self.assertRaisesRegex(ValueError, 'selector'):
            adapters.selectors()
