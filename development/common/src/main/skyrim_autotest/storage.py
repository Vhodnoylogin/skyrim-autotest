"""Read, fingerprint and atomically publish runtime files."""
from contextlib import contextmanager
import errno
import math
import hashlib
import json
import os
from pathlib import Path
import time
import uuid


def json_checks(duplicate='Duplicate JSON key: {}', nonfinite='Non-JSON numeric constant: {}', error=ValueError):
    """Shared decoder hooks, preserving each wire format's diagnostics and exception type."""
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise error(duplicate.format(key))
            result[key] = value
        return result

    def reject(value):
        raise error(nonfinite.format(value))

    return dict(object_pairs_hook=unique, parse_constant=reject if nonfinite else None)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def atomic_json(path, value, *, compact=False):
    # Encode before opening the temporary file. A multi-MiB run state otherwise
    # makes hundreds of thousands of tiny writes on every checkpoint.
    payload = json.dumps(value, ensure_ascii=False, indent=None if compact else 2,
                         separators=(',', ':') if compact else None)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(20):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                # The guardian may have the target open during one snapshot.
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        temp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')


atomic = atomic_json


class InboxBusy(OSError):
    """Known contention before reading or mutating any inbox state."""


@contextmanager
def locked(folder, wait=0):
    if not math.isfinite(wait) or not 0 <= wait <= 2:
        raise ValueError('Inbox lock wait must be finite and between0 and2seconds')
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "consumer.lock").open("a+b") as stream:
        # Windows denies reading a byte another process locked. File size does
        # not read that byte and lets us classify actual lock acquisition busy.
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
        else:
            import fcntl
        deadline = time.monotonic() + wait
        while True:
            try:
                if os.name == 'nt':
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise InboxBusy('Consumer lock busy before inbox access') from error
                time.sleep(min(.01, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
