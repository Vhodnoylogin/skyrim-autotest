"""Synthetic distribution controls for the offline release intake."""

import hashlib
import json
from pathlib import Path
import stat
import tempfile
import unittest
from zipfile import ZipFile, ZipInfo

from skyrim_autotest import __version__, executor_sources
from skyrim_autotest.restart_budget import digest
from tools.release_bundle import verify_bundle


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class ReleaseBundleTests(unittest.TestCase):
    def test_operator_assets_are_scoped_to_known_names(self):
        from tools.release_bundle import _source_name
        for name in ('board.html', 'LICENSE'):
            self.assertTrue(_source_name('tools/polygon/' + name))
            self.assertFalse(_source_name('other/' + name))
        self.assertFalse(_source_name('tools/polygon/other.html'))

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.portable = {'skyrim_autotest/' + name: data for name, data in
                         executor_sources.read(Path(executor_sources.__file__).parent).items()}
        self.portable.update({'LICENSE': b'fixture license', 'run.py': b'# fixture run',
                              'dependencies.json': b'{"fixture":true}', 'docs/manual.md': b'(../skyrim_autotest/examples/a)',
                              'integrations/bridge.js': b'// fixture adapter',
                              'agent-kit/START-HERE.md': b'fixture start', 'agent-kit/PROMPT.txt': b'fixture prompt',
                              'agent-kit/test-plan.example.json': b'{"fixture":true}'})
        self.names = {'portable': f'skyrim-autotest-{__version__}-portable.zip',
                      'wheel': f'skyrim_autotest-{__version__}-py3-none-any.whl',
                      'agent-kit': f'skyrim-autotest-{__version__}-agent-kit.zip'}

    def write(self, *, kit_extra=None, wheel_extra=None):
        kit = dict(self.portable)
        for name in ('START-HERE.md', 'PROMPT.txt', 'test-plan.example.json'):
            kit[name] = self.portable['agent-kit/' + name]
        kit.update(kit_extra or {})
        wheel = {name: data for name, data in self.portable.items() if name.startswith('skyrim_autotest/')}
        for name, data in self.portable.items():
            if name.startswith(('agent-kit/', 'integrations/')):
                wheel['skyrim_autotest/' + name] = data
        wheel['skyrim_autotest/docs/manual.md'] = b'(../examples/a)'
        wheel['skyrim_autotest/docs/dependencies.json'] = self.portable['dependencies.json']
        info = f'skyrim_autotest-{__version__}.dist-info/'
        for name in ('METADATA', 'WHEEL', 'entry_points.txt', 'RECORD'):
            wheel[info + name] = b'fixture metadata'
        wheel[info + 'licenses/LICENSE'] = self.portable['LICENSE']
        wheel.update(wheel_extra or {})

        artifacts = []
        for role, entries in [('portable', self.portable), ('wheel', wheel), ('agent-kit', kit)]:
            path = self.path / self.names[role]
            with ZipFile(path, 'w') as archive:
                for name, data in sorted(entries.items()):
                    if name == 'symlink-fixture.txt':
                        metadata = ZipInfo(name)
                        metadata.create_system = 3
                        metadata.external_attr = (stat.S_IFLNK | 0o777) << 16
                        archive.writestr(metadata, data)
                    else:
                        archive.writestr(name, data)
            artifacts.append({'name': path.name, 'sha256': _sha(path.read_bytes()), 'size': path.stat().st_size})
        manifest = {'schemaVersion': 1, 'version': __version__, 'pythonRuntimeDependencies': [], 'artifacts': artifacts,
                    'sourceFiles': {name: _sha(data) for name, data in self.portable.items()}}
        raw = json.dumps(manifest).encode('utf-8')
        (self.path / 'manifest.json').write_bytes(raw)
        return _sha(raw)

    def test_verifies_package_identity_and_all_three_artifacts(self):
        self.portable['native/devbench/VRDeviceProvenance.inl'] = b'// fixture native source'
        pin = self.write()
        bundle = verify_bundle(self.path, pin)
        self.assertEqual(bundle['manifestSha256'], pin)
        self.assertEqual(bundle['executorSourceSha256'],
                         digest(executor_sources.catalogue(executor_sources.read(Path(executor_sources.__file__).parent))))
        self.assertEqual({row['name'] for row in bundle['artifacts']}, set(self.names.values()))

    def test_refuses_inline_source_outside_the_native_tree(self):
        self.portable['tools/unexpected.inl'] = b'// outside the native tree'
        pin = self.write()
        with self.assertRaisesRegex(ValueError, 'portable source file manifest'):
            verify_bundle(self.path, pin)

    def test_rejects_tampered_manifest_and_artifact_even_with_same_size(self):
        pin = self.write()
        with self.assertRaisesRegex(ValueError, 'manifest differs'):
            verify_bundle(self.path, '0' * 64)
        path = self.path / self.names['portable']
        original = path.read_bytes()
        path.write_bytes(b'!' + original[1:])
        with self.assertRaisesRegex(ValueError, 'artifact SHA-256 differs'):
            verify_bundle(self.path, pin)

    def test_refuses_rehashed_traversal_and_nonregular_members(self):
        for name in ('../escape.txt', 'dir/../escape.txt', 'symlink-fixture.txt', 'CON.txt', 'RUN.PY/shadow.txt'):
            with self.subTest(name=name):
                pin = self.write(kit_extra={name: b'unsafe fixture'})
                with self.assertRaisesRegex(ValueError, 'Unsafe'):
                    verify_bundle(self.path, pin)

    def test_refuses_rehashed_wheel_parity_mismatch_and_extra_payload(self):
        for name in ('skyrim_autotest/runner.py', 'skyrim_autotest/extra.dll'):
            with self.subTest(name=name):
                pin = self.write(wheel_extra={name: b'changed bytes'})
                with self.assertRaisesRegex(ValueError, 'Wheel archive contents differ'):
                    verify_bundle(self.path, pin)

    def test_refuses_release_built_from_different_executor_bytes(self):
        self.portable['skyrim_autotest/runner.py'] += b'\n# different executor\n'
        pin = self.write()
        with self.assertRaisesRegex(ValueError, 'Executing package differs'):
            verify_bundle(self.path, pin)
