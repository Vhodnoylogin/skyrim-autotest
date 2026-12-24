import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from tools.source_layout import DEV


class BundledPolygon(unittest.TestCase):
    def test_default_operator_rejects_unknown_root_without_creating_queue(self):
        series = DEV / 'tools/polygon_series.py'
        with tempfile.TemporaryDirectory() as folder:
            run = subprocess.run([sys.executable, '-I', '-B', str(series), '--root',
                                  folder, '--request', 'missing.json'], cwd=folder,
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn('Missing shared Polygon queue', run.stderr)
            self.assertEqual(list(Path(folder).iterdir()), [])
