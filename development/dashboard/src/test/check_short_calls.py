"""Exercise Windows queue clients in separate processes, using a disposable database."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch
import uuid


def check(folder, db):
    sys.path.insert(0, str(folder))
    from skyrim_autotest import dashboard

    def call(action, token, *args, fail=False):
        cmd = [sys.executable, '-I', '-B', '-X', 'utf8', folder / 'run.py', '--db', db, action, '--token', token, *args]
        proc = subprocess.run(cmd, capture_output=True, timeout=15)
        assert proc.returncode == (2 if fail else 0), (proc.stdout, proc.stderr)
        reply = json.loads(proc.stdout)
        assert token not in proc.stdout.decode()
        if fail:
            assert reply['status'] == 'error' and not reply['canLaunch']
        return reply

    a, b, c = [uuid.uuid4().hex for _ in range(3)]
    def request(token, edition):
        return call('request', token, '--requester', edition, '--build', 'offline', '--edition', edition)

    first = request(a, 'se')
    assert first == request(a, 'se') and first['position'] == 0 and not first['canLaunch']
    assert request(b, 'vr')['position'] == 1
    assert not call('acquire', b)['canLaunch']
    with patch.object(dashboard, '_busy_processes', return_value=['simulated busy']):
        assert not dashboard.short_call(db, 'acquire', token=a)['canLaunch']
    with ThreadPoolExecutor(4) as pool:
        grants = list(pool.map(lambda key: call('acquire', key), [a, b, a, a]))
    assert sum(row['canLaunch'] for row in grants) == 1 and not grants[1]['canLaunch']
    assert call('status', a)['status'] == 'acquired'
    assert not call('acquire', a)['canLaunch']
    call('cancel', a, fail=True)
    call('release', a, fail=True)
    call('release', b, '--restored', fail=True)
    call('status', c, fail=True)
    with patch.object(dashboard, '_busy_processes', return_value=['simulated busy']):
        assert dashboard.short_call(db, 'release', token=a, restored=True)['busy']
    with sqlite3.connect(db) as conn:
        try:
            conn.execute('UPDATE notices SET closed=1 WHERE id=?', (first['id'],))
        except sqlite3.IntegrityError:
            conn.rollback()
        else:
            raise AssertionError('legacy close bypassed owner')
    conn.close()
    assert request(c, 'se')['position'] == 2
    assert call('cancel', c)['status'] == 'closed'
    assert call('status', b)['position'] == 1
    assert call('release', a, '--restored')['status'] == 'closed'
    assert call('acquire', b)['canLaunch']
    assert not call('acquire', a)['canLaunch']
    assert call('release', b, '--restored')['status'] == 'closed'
    assert dashboard.operate(db, 'list')['notices'] == []
    print('PASS: exclusive grant, replay, simulated busy, legacy close, cancel, FIFO, release')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as root:
        check(Path(sys.argv[1]).resolve(), Path(root) / 'launch queue.sqlite3')
