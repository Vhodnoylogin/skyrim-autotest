"""Copy an owned fixture from the same byte streams that are fingerprinted."""
from contextlib import ExitStack
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile


_EXTENSIONS = ('ess', 'skse')
_CHUNK_SIZE = 1024 * 1024


def _name(stem, extension):
    if type(stem) is not str or not re.fullmatch(r'[A-Za-z0-9_-]+', stem):
        raise ValueError('Invalid fixture save name')
    return f'{stem}.{extension}'


def stage(source_directory, target_directory, stem, fixture):
    """Verify both streams before either exact copy is published as a save."""
    pending = []
    with ExitStack() as staging:
        for extension in _EXTENSIONS:
            name = _name(stem, extension)
            with (source_directory / name).open('rb') as source:
                digest = sha256()
                with NamedTemporaryFile(dir=target_directory, prefix='.autotest-fixture-',
                                        suffix='.tmp', delete=False) as copy:
                    temporary = Path(copy.name)
                    staging.callback(temporary.unlink, missing_ok=True)
                    while chunk := source.read(_CHUNK_SIZE):
                        digest.update(chunk)
                        copy.write(chunk)
                if digest.hexdigest() != fixture[extension + 'Sha256']:
                    raise ValueError('Save fixture hash mismatch: ' + extension)
                metadata = os.fstat(source.fileno())
            os.utime(temporary, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
            pending.append((temporary, target_directory / name, stat.S_IMODE(metadata.st_mode)))
        for temporary, destination, mode in pending:
            os.replace(temporary, destination)
            os.chmod(destination, mode)


def verify(directory, stem, fixture):
    """Require both named files in the owned save directory to retain their pins."""
    for path in (directory.parent, directory):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Owned fixture save directory is not a regular directory')
    for extension in _EXTENSIONS:
        path = directory / _name(stem, extension)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Owned fixture save is not a regular file: ' + extension)
        with path.open('rb') as source:
            if file_digest(source, 'sha256').hexdigest() != fixture[extension + 'Sha256']:
                raise ValueError('Owned fixture save hash mismatch: ' + extension)
