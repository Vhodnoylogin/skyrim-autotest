"""Windows acceptance check. Pass an extracted Dashboard installer folder."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def check(setup):
    with tempfile.TemporaryDirectory() as root:
        target = Path(root) / 'Dashboard test'
        python = [sys.executable, '-I', '-B', '-X', 'utf8']
        command = [*python, setup / 'install.py', target]
        subprocess.run(command, check=True)
        subprocess.run(command, check=True)
        assert not any(f.suffix.lower() in ('.cmd', '.bat', '.exe', '.zip') for f in target.rglob('*'))
        launcher = [*python, target / 'run.py', 'list', '--json']
        before = json.loads(subprocess.check_output(launcher))
        if before['viewerOpen']:
            raise RuntimeError('Close the existing viewer before this check')
        with subprocess.Popen([*python, target / 'run.py', 'watch']) as viewer:
            try:
                for _ in range(30):
                    state = json.loads(subprocess.check_output(launcher))
                    if state['viewerOpen']:
                        break
                    time.sleep(.1)
                assert state['viewerOpen'] and state['database'] == before['database']
                assert b'already open' in subprocess.check_output([*python, target / 'run.py', 'watch'], timeout=5)
            finally:
                viewer.terminate()
        assert not json.loads(subprocess.check_output(launcher))['viewerOpen']
        marker = target / 'local.txt'
        marker.write_bytes(b'preserve')
        assert subprocess.run(command).returncode != 0 and marker.read_bytes() == b'preserve'


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
