"""Hash and atomically write build inputs and outputs."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time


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


def atomic_write(path, data, *, replace=False, attempts=1):
    """Publish complete text or bytes in the same directory. Never clobber by default."""
    path = Path(path)
    if attempts < 1 or (not replace and attempts != 1):
        raise ValueError('Only a replace operation can retry')
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.autotest-', suffix='.tmp')
    try:
        text = isinstance(data, str)
        with os.fdopen(fd, 'w' if text else 'wb', encoding='utf-8' if text else None) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if not replace:
            # Windows rename fails if the destination exists, including in
            # AppContainer where creating hard links can be forbidden.
            if os.name == 'nt':
                os.rename(name, path)
                name = None
            else:
                os.link(name, path)
            return
        for attempt in range(attempts):
            try:
                os.replace(name, path)
                name = None
                return
            except PermissionError:
                # The guardian may have the target open during one snapshot.
                if attempt + 1 == attempts:
                    raise
                time.sleep(.05)
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def atomic_json(path, value, *, compact=False):
    payload = json.dumps(value, ensure_ascii=False, indent=None if compact else 2,
                         separators=(',', ':') if compact else None)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, payload, replace=True, attempts=20)
