"""Create-only private artifacts for local owner reply delivery."""
import hashlib
import json

from .command_bus import external_path
from .storage import atomic_write


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            + '\n').encode('utf-8')


def publish(path, value):
    path = external_path(path, 'owner reply artifact')
    data = json_bytes(value)
    atomic_write(path, data)
    return hashlib.sha256(data).hexdigest()
