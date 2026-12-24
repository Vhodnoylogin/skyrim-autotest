"""Poll the same Dashboard queue without keeping executor modules loaded."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

from polygon import session_root, write


def service(root, interval, once=False):
    dashboard = Path(__file__).with_name('polygon.py')
    python = Path(sys.executable)
    if python.name.lower() == 'pythonw.exe':
        python = python.with_name('python.exe')
    status = root / 'local/skyrim-polygon/standing-dispatch-status.json'
    previous = None
    while True:
        call = subprocess.run([str(python), '-B', str(dashboard), '--root', str(root),
                               'dispatch-standing'], capture_output=True, encoding='utf-8', errors='replace',
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            observed = json.loads(call.stdout)
            if not isinstance(observed, dict):
                raise ValueError('Expected a Dashboard object')
        except ValueError:
            observed = {'status': 'error', 'detail': 'Dashboard did not return a JSON response'}
        if call.returncode and 'error' in observed:
            observed = {'status': 'error', 'detail': observed['error']}
        if not call.returncode and observed.get('status') not in {'idle', 'disabled', 'waiting'}:
            observed = {key: observed[key] for key in ('id', 'status', 'executionOutcome', 'restored')
                        if key in observed}
        if observed != previous:
            write(status, {'atUtc': time.time(), 'exitCode': call.returncode, **observed})
            previous = observed
        if once:
            return call.returncode
        time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--interval', type=int, default=10, choices=range(5, 61))
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    return service(session_root(args.root), args.interval, args.once)


if __name__ == '__main__':
    raise SystemExit(main())
