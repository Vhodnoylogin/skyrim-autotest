"""Read, fingerprint and atomically publish runtime files."""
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
    with temp.open('x', encoding='utf-8') as f:
        f.write(payload)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(20):
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            # Windows can briefly deny replacement while the guardian reads it.
            if attempt == 19:
                raise
            time.sleep(.05)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')
