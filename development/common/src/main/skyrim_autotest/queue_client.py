"""Detect the optional Launch Queue on disk. Only dispatch binds its Python API."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from weakref import WeakSet
from hashlib import sha256
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import os
from pathlib import Path
import stat
import sys


# Files published in standalone Dashboard releases. Never import an arbitrary
# directory, its package initializer, its bytecode caches or a substituted file.
SOURCES = {
    '0.6.0': 'f7c1725597889dac85c5790f4a6f4cd0d7ed9d54ff4cd97d0f2c9f8857f86c40',
    '0.5.1': '5c1bce973eefd2701b5afe7a0268573545da65fc0c853195098da36d108fdeff',
    '0.5.2': '93e12e69a136d50479c9a3042910f83928ec49499bd8b23b017ebfba24f48478',
    '0.5.3': 'eab8bef6ba36129434306f3eb615df884896492c16de82f1dc1b4a3556ab15b4',
    '0.5.4': '6ab99cb0e7f25328de825607d5bef2db852bb80d367c26bdd475a26e4ea1bcb7',
    '0.5.5': 'e405ac76b8b4a78b541e8bed99938e46701892716bc6d711ba89385bd5b6bb7d',
}
ENV = 'SKYRIM_LAUNCH_QUEUE'


@dataclass(frozen=True)
class Installation:
    source: Path
    version: str

    def report(self):
        return dict(installed=True, version=self.version, directory=str(self.source.parents[1]), mode='queue')


def locations(mo2=None):
    standard = Path.home() / 'AppData' / 'Local' / 'Skyrim Launch Queue'
    override = os.environ.get(ENV)
    if override is not None:
        path = Path(override)
        if not path.is_absolute():
            raise ValueError(ENV + ' must point to the absolute Dashboard application directory')
        yield standard if path.resolve() == standard else path
    if local := os.environ.get('LOCALAPPDATA'):
        yield Path(local) / 'Skyrim Launch Queue'
    # AppContainer can virtualize LOCALAPPDATA even for a host installation.
    yield standard
    if mo2:
        instance = Path(mo2)
        if instance.is_absolute() and instance.parent.name.casefold() == 'mo2':
            tools = instance.parent.parent / 'Tools'
            yield tools / 'Skyrim Launch Queue'
            yield tools / 'Skyrim Dashboard'


def _source(path):
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Redirected Launch Queue path: ' + str(item))
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 256 * 1024:
        raise ValueError('Invalid Launch Queue source')
    return path.read_bytes()


def detect(mo2=None):
    """No imports of queue code, probes of a running process, database reads or writes."""
    for directory in locations(mo2):
        try:
            directory.lstat()
        except FileNotFoundError:
            continue
        source = directory / 'skyrim_autotest/dashboard.py'
        try:
            digest = sha256(_source(source)).hexdigest()
        except FileNotFoundError as error:
            raise ValueError('Incomplete Launch Queue in ' + str(directory)) from error
        for version, pin in SOURCES.items():
            if digest == pin:
                return Installation(source, version)
        raise ValueError('Unrecognized Launch Queue API in ' + str(directory))
    return None


def describe(mo2=None):
    try:
        item = detect(mo2)
    except (ValueError, OSError) as error:
        return dict(installed=None, mode='invalid', reason=str(error))
    return item.report() if item else dict(installed=False, mode='direct')


class _PinnedSource(SourceFileLoader):
    def get_code(self, fullname):
        raw = _source(Path(self.path))
        if sha256(raw).hexdigest() != SOURCES[self.version]:
            raise ValueError('Launch Queue changed since detection')
        return self.source_to_code(raw, self.path)


def bind(item):
    """Load only the verified API. Native process checks use the runner's own native module."""
    name = __package__ + '._external_dashboard'
    loader = _PinnedSource(name, str(item.source))
    loader.version = item.version
    api = module_from_spec(spec_from_loader(name, loader))
    loader.exec_module(api)
    if api.QUEUE_VERSION != item.version:
        raise ValueError('Launch Queue version mismatch')
    _queued_types.add(api.LaunchQueued)
    return api


_queued_types = WeakSet()
_active = ContextVar('launch_queue_api', default=None)


def current():
    from .config import P
    item = detect(P.value.get('mo2'))
    return bind(item) if item else None


@contextmanager
def connection():
    """Resolve once at dispatch. Keep one verified API through reservation and cleanup."""
    api = current()
    token = _active.set(api)
    try:
        yield api
    finally:
        _active.reset(token)


def require():
    api = _active.get() or current()
    if api is None:
        raise ValueError('An existing ticket requires the original Launch Queue installation')
    return api


def queued(error):
    source = sys.modules.get(__package__ + '.dashboard')
    return type(error) in _queued_types or bool(source and isinstance(error, source.LaunchQueued))
