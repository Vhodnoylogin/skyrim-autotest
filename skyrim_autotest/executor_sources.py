"""Capture the package-root files used for executor source evidence."""

import hashlib
from pathlib import Path


def read(package: Path) -> dict[str, bytes]:
    """Read one collection of package-root Python, header and JSON files."""
    return {path.name: path.read_bytes() for path in sorted(package.iterdir())
            if path.suffix in ('.py', '.h', '.json') and path.is_file()}


def catalogue(snapshot: dict[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(raw).hexdigest() for name, raw in snapshot.items()}


def preserve(directory: Path, snapshot: dict[str, bytes]) -> None:
    """Write the captured bytes into the already-created archive directory."""
    for name, raw in snapshot.items():
        with (directory / name).open('xb') as stream:
            stream.write(raw)


def require_current(package: Path, expected: dict[str, str], reason: str) -> None:
    """Require the same complete filename and digest set as the snapshot."""
    if catalogue(read(package)) != expected:
        raise ValueError(reason)
