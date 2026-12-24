"""Verify cache and source-race behavior in independent Python processes."""
from importlib.util import cache_from_source
import os
from pathlib import Path
from tools.source_layout import MAIN, BUILD
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest

from skyrim_autotest import __version__


class SourceImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.distribution = self.root / 'distribution'
        self.package = self.distribution / 'skyrim_autotest'
        repo = BUILD
        shutil.copytree(MAIN / self.package.name, self.package, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(repo / 'run.py', self.distribution / 'run.py')

    def expire_source_with_matching_cache(self, filename):
        source = self.package / filename
        stale = self.root / 'old-source.py'
        old = b"raise SystemExit('stale code executed')\n"
        stale.write_bytes(old.ljust(source.stat().st_size))
        os.utime(stale, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns))
        cached = cache_from_source(str(source))
        py_compile.compile(str(stale), cfile=cached, dfile=str(source), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        return cached

    def invoked(self, *args, cwd=None):
        return subprocess.run([sys.executable, '-B', *args], cwd=cwd or self.root,
                              capture_output=True, encoding='utf-8', timeout=20)

    def test_portable_ignores_stale_initializer_and_cli_even_in_isolated_python(self):
        self.expire_source_with_matching_cache('__init__.py')
        self.expire_source_with_matching_cache('cli.py')
        result = self.invoked('-I', str(self.distribution / 'run.py'), '--version')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), __version__)
        self.assertFalse(list(self.distribution.glob('.autotest-unused-cache-*')))

    def test_module_entrypoint_ignores_stale_cli_after_initializer(self):
        self.expire_source_with_matching_cache('cli.py')
        result = self.invoked('-m', 'skyrim_autotest', '--version', cwd=self.distribution)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), __version__)

    def test_sourceless_package_module_is_refused(self):
        source = self.root / 'old-module.py'
        source.write_text("raise SystemExit('stale code executed')\n", encoding='utf-8')
        py_compile.compile(str(source), cfile=str(self.package / 'old_module.pyc'), doraise=True)
        result = self.invoked('-c', 'import skyrim_autotest.old_module', cwd=self.distribution)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Skyrim Autotest requires source for skyrim_autotest.old_module', result.stderr)

    def test_guardian_ignores_stale_initializer_planted_after_parent_import(self):
        cached = self.expire_source_with_matching_cache('__init__.py')
        detached = self.root / 'stale.pyc'
        shutil.move(cached, detached)
        self.expire_source_with_matching_cache('cli.py')
        script = """
import json, shutil, subprocess, sys
sys.path.insert(0, sys.argv[1])
from skyrim_autotest import runner
shutil.copyfile(sys.argv[2], sys.argv[3])
result = subprocess.run(runner.guardian_command(sys.argv[4]), capture_output=True, encoding='utf-8', timeout=10)
print(json.dumps([result.returncode, result.stdout, result.stderr]))
"""
        result = self.invoked('-I', '-c', script, str(self.distribution), str(detached), cached,
                              str(self.root / 'unregistered-run'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('state.json', result.stdout)
        self.assertNotIn('stale code executed', result.stdout)

    def test_source_catalogue_cannot_match_bytes_changed_after_import(self):
        script = r"""
from pathlib import Path
from skyrim_autotest import cli, executor_sources
package = Path(cli.__file__).parent
path = package / 'cli.py'
path.write_bytes(path.read_bytes() + b'\n# modified after import\n')
observed = executor_sources.catalogue(executor_sources.read(package))
executor_sources.require_current(package, observed, 'catalogue check failed')
"""
        result = self.invoked('-c', script, cwd=self.distribution)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Executor source differs from the bytes loaded by Python: cli.py', result.stderr)
