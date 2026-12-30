"""Offline checks for the inputs shared across the native targets."""
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from tools.native import devbench_api as sdk, verify_sdk
from skyrim_autotest.api_contract import MINIMUM_DEVBENCH, STOCK_DEVBENCH_SHA256


class SharedSdkTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(TemporaryDirectory()))
        self.files = {name: (name + '\n').encode() for name in sdk.FILES}
        for name, data in self.files.items():
            (self.folder / name).write_bytes(data)
        self.pins = sdk.pin()
        self.pins['sdk']['files'] = {name: hashlib.sha256(value).hexdigest() for name, value in self.files.items()}
        self.fetch = stack.enter_context(mock.patch.object(sdk.urllib.request, 'urlopen', side_effect=AssertionError('offline')))

    def test_single_runtime_and_sdk_pin(self):
        pin = sdk.pin()
        self.assertEqual(pin['versionMinimum'], MINIMUM_DEVBENCH)
        self.assertEqual(pin['observedVersion'], MINIMUM_DEVBENCH)
        self.assertEqual(pin['observedDllSha256'], STOCK_DEVBENCH_SHA256)
        self.assertRegex(pin['sourceCommit'], r'^[a-f0-9]{40}$')
        for digest in pin['sdk']['files'].values():
            self.assertRegex(digest, r'^[a-f0-9]{64}$')

    def test_installation_guides_use_the_runtime_minimum(self):
        root = sdk.TOOLS.parent
        source = (root / 'common/src/main').is_dir()
        kit = root / 'common/src/main' if source else root
        docs = root / 'docs'
        guides = [kit / 'agent-kit/START-HERE.md', docs / 'nexus.md', docs / 'platform.md',
                  docs / 'agent-testing.md', docs / 'standalone.md', docs / 'photography-se-capture.md']
        if source:
            guides.append(docs / 'nexus-description.bbcode')
        for guide in guides:
            with self.subTest(name=guide.name):
                text = guide.read_text(encoding='utf-8')
                self.assertIn('DevBench ' + MINIMUM_DEVBENCH, text)

    def test_missing_license_invalidates_the_whole_pin(self):
        del self.pins['sdk']['files']['COPYING']
        lock = self.folder / 'lock.json'
        lock.write_text(json.dumps({'required': [self.pins]}))
        with mock.patch.object(sdk, 'LOCK', lock), self.assertRaises(ValueError):
            sdk.pin()

    def test_compile_and_package_consume_identical_sources(self):
        with mock.patch.object(sdk, 'pin', return_value=self.pins):
            folder = self.folder / 'staged'
            result = sdk.stage(folder, self.folder)
            self.assertEqual({Path(r['path']).name: r['sha256'] for r in result}, self.pins['sdk']['files'])
            notices = sdk.notices(folder)
            self.assertIn(self.pins['sourceCommit'].encode(), notices['README.txt'])
            for name, data in self.files.items():
                self.assertEqual(notices[name + '.txt'], data)
                self.assertEqual((folder / name).read_bytes(), data)
            with self.assertRaises(FileExistsError):
                sdk.stage(folder, self.folder)
            (folder / 'DevBenchAPI.cpp').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                sdk.notices(folder)

    def test_missing_or_modified_input_never_falls_back_or_stages_a_partial_sdk(self):
        target = self.folder / 'staged'
        with mock.patch.object(sdk, 'pin', return_value=self.pins):
            for name, data in self.files.items():
                source = self.folder / name
                source.write_bytes(data + b'!')
                with self.subTest(name=name), self.assertRaises(ValueError):
                    sdk.stage(target, self.folder)
                source.unlink()
                with self.assertRaises(FileNotFoundError):
                    sdk.stage(target, self.folder)
                source.write_bytes(data)
            self.assertFalse(target.exists())
            self.fetch.assert_not_called()

    def test_download_uses_the_commit_and_the_same_pins(self):
        def fetch(url, *, timeout):
            self.assertIn('/' + self.pins['sourceCommit'] + '/include/', url)
            self.assertGreater(timeout, 0)
            return io.BytesIO(self.files[url.rsplit('/', 1)[1]])

        self.fetch.side_effect = fetch
        with mock.patch.object(sdk, 'pin', return_value=self.pins):
            sdk.stage(self.folder / 'downloaded')
            self.assertEqual(self.fetch.call_count, len(sdk.FILES))
            with self.assertRaises(ValueError):
                sdk.notices(None)


class SdkInventoryTests(TestCase):
    def test_all_sdk_headers_and_names_matter_but_the_install_directory_does_not(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            first, other = folder / 'first', folder / 'other'
            for base in (first, other):
                (base / 'api').mkdir(parents=True)
                (base / 'api/header.h').write_bytes(b'first')
                (base / 'traits.inl').write_bytes(b'second')
            expected = verify_sdk.tree(first)
            self.assertEqual(expected['count'], 2)
            self.assertEqual(expected, verify_sdk.tree(other))
            (other / 'api/header.h').write_bytes(b'changed')
            self.assertNotEqual(expected, verify_sdk.tree(other))
            (other / 'api/header.h').write_bytes(b'first')
            (other / 'api/header.h').rename(other / 'header.h')
            self.assertNotEqual(expected, verify_sdk.tree(other))
            (first / 'api/more.hpp').write_bytes(b'first')
            self.assertNotEqual(expected, verify_sdk.tree(first))

    def test_selected_translation_units_are_pinned_too(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            source = folder / 'wait.cpp'
            source.write_bytes(b'first')
            expected = verify_sdk.inventory(folder, [source])
            source.write_bytes(b'changed')
            self.assertNotEqual(expected, verify_sdk.inventory(folder, [source]))
            source.unlink()
            with self.assertRaises(FileNotFoundError):
                verify_sdk.inventory(folder, [source])

    def test_reject_empty_headers_and_duplicate_libraries(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            lib = folder / 'provider.lib'
            lib.write_bytes(b'test')
            with self.assertRaises(ValueError):
                verify_sdk.tree(folder)
            with self.assertRaises(ValueError):
                verify_sdk.libraries([lib, lib])

    def test_pins_guard_both_editions_and_omit_optional_modules(self):
        from tools.native.build_physics import modules_for
        with TemporaryDirectory() as work:
            folder = Path(work)
            dll = folder / 'cbp.dll'
            dll.write_bytes(b'se')
            pins = {ed: dict(basename=dll.name, sha256=hashlib.sha256(ed.encode()).hexdigest())
                    for ed in ('se', 'vr')}
            lock = folder / 'sdk.json'
            lock.write_text(json.dumps(dict(requiredModules=dict(cbpc=pins))))
            with mock.patch.object(verify_sdk, 'LOCK', lock):
                inputs = {'cbpc': {'se': dll, 'vr': dll}}
                self.assertEqual(modules_for('geometry', 'vr', inputs), ())
                self.assertEqual(modules_for('cbpc', 'se', inputs), (dll.resolve(),))
                with self.assertRaisesRegex(ValueError, 'vr'):
                    modules_for('cbpc', 'vr', inputs)
                dll.write_bytes(b'vr')
                with self.assertRaisesRegex(ValueError, 'se'):
                    modules_for('cbpc', 'se', inputs)

    def test_incorrect_header_or_library_pin_stops_before_build(self):
        lock = json.loads(verify_sdk.LOCK.read_bytes())
        for key in ('worldSE', 'physics', 'waitSE'):
            inputs = lock[key]
            verify_sdk.verify(key, inputs)
            for field in ('headers', 'libraries'):
                changed = dict(inputs[field])
                name = next(iter(changed))
                del changed[name]
                with self.subTest(group=key, field=field), self.assertRaisesRegex(ValueError, name):
                    verify_sdk.verify(key, {**inputs, field: changed})
