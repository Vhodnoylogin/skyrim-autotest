"""Serialize native SE waits against the normal animation update on the affected runtime."""
from contextlib import contextmanager
import hashlib
import mmap
from pathlib import Path, PureWindowsPath
import struct
import time


RUNTIME = '1.7.104.0'
DLL = 'AutotestSEWait.dll'
DESTINATION = 'SKSE/Plugins/' + DLL
SHA256 = '324bcbed43085aba82ffb993a51ec0621ac8f5781b840bb82b07fcd325d34461'
_PROTOCOL = 1

# Page in native/wait/WaitScope.h. Aligned uint32 writes, one writer per field.
_PAGE = struct.Struct('<IIQ7I4x')
_REQUEST, _BUDGET = 5, 6
_CLEAR, _ARM, _CANCEL = 0, 1, 2
_LOADING, _IDLE, _ARMED, _STARTED, _FINISHED, _CANCELLED, _REJECTED, _FAULT, _INTERRUPTED = range(9)


def _affected(configuration):
    from .installation import game_version
    version = game_version(Path(configuration['game']) / 'SkyrimSE.exe')
    if not version:
        raise ValueError('Cannot identify the Skyrim SE runtime for native game wait')
    return version == RUNTIME


def _pin(configuration):
    from .launch_vfs import configured_plan
    for row in configured_plan(configuration):
        if PureWindowsPath(row['path']) == PureWindowsPath(DESTINATION):
            if row.get('sha256') != SHA256 or row.get('absent'):
                raise ValueError('Conflicting SE wait DLL pin')
            return row
    return None


def prepare(configuration):
    """Bind the same staged file to config-check, dispatch, VFS proof and rollback."""
    if not _affected(configuration) or _pin(configuration):
        return configuration
    source = Path(__file__).resolve().with_name(DLL)
    if (not source.is_file() or source.stat().st_size > 4 * 1024 * 1024
            or hashlib.sha256(source.read_bytes()).hexdigest() != SHA256):
        raise ValueError(f'Missing or changed {DLL} for Skyrim SE {RUNTIME}. '
                         'Check the SE installation or stage the pinned build.')
    staged = {'destination': DESTINATION, 'source': str(source), 'sha256': SHA256}
    result = dict(configuration, staged_plugins=[*configuration.get('staged_plugins', ()), staged])
    if not _pin(result):
        raise ValueError('SE wait DLL missing from the staged VFS plan')
    return result


def _mapping(game):
    name = f"Local\\SkyrimAutotest.SE.Wait.v1.{game['pid']}.{game['birth']}"
    return mmap.mmap(-1, _PAGE.size, tagname=name)


def _read(page, game, owner=None):
    version, pid, birth, tid, request, _, sequence, state, first, last = _PAGE.unpack_from(page)
    if ((version, pid, birth) != (_PROTOCOL, game['pid'], game['birth'])
            or not tid or owner is not None and tid != owner):
        raise ValueError('SE wait channel identity changed or unavailable')
    return tid, request, sequence, state, first, last


def _idle(page, game, owner=None):
    tid, request, seq, state, _, _ = _read(page, game, owner)
    if request != _CLEAR or state != _IDLE or seq == 0xffffffff:
        raise ValueError('SE wait channel is not idle')
    return tid, seq


def qualify(backend, game):
    from .mapped_images import collect
    configuration = backend.s.state['configuration']
    if not _affected(configuration):
        return None
    if not _pin(configuration):
        raise ValueError('Native game wait on this runtime requires a pinned SE wait DLL before launch')
    image = collect(game, {DLL.casefold(): SHA256}, backend.end)[DLL.casefold()]
    with _mapping(game) as page:
        owner, sequence = _idle(page, game)
    return {'protocol': _PROTOCOL, 'runtime': RUNTIME, 'ownerThread': owner, 'sequence': sequence, 'image': image}


@contextmanager
def guarded(backend, entry, capability):
    """Bracket one command. No timeout path ever sends a second game request."""
    game, owner = entry['world']['game'], capability['ownerThread']
    with _mapping(game) as page, memoryview(page).cast('I') as words:
        _, previous = _idle(page, game, owner)
        if previous != capability['sequence']:
            raise ValueError('SE wait channel advanced outside the owned scenario')
        sequence = previous + 1

        def require(command, target, pending=()):
            deadline = min(backend.end, time.monotonic() + 2)
            while True:
                _, request, seq, state, first, last = _read(page, game, owner)
                if time.monotonic() >= deadline:
                    raise TimeoutError(f'SE wait acknowledgement expired at state {state}')
                if request != command:
                    raise ValueError('SE wait request changed')
                if state == _INTERRUPTED and seq == sequence:
                    proof.update(interrupted=True, startThread=first, stopThread=last)
                    raise ValueError('Skyrim reported an interrupted wait. Do not replay it.')
                if state == target and seq == sequence:
                    if target == _FINISHED and (first, last) != (owner, owner):
                        raise ValueError('SE wait did not start and finish on the game window thread')
                    if target in (_ARMED, _CANCELLED) and (first or last):
                        raise ValueError('Unexpected SE wait event before dispatch or after refusal')
                    return first, last
                if state not in pending or (seq != sequence and not (state == _IDLE and seq == previous)):
                    raise ValueError(f'SE wait refused or out of sequence at state {state}, sequence {seq}')
                time.sleep(.010)

        proof = entry['seWait'] = {'ownerThread': owner, 'sequence': sequence}
        words[_BUDGET] = int(backend.remaining() * 1000)
        words[_REQUEST] = _ARM
        try:
            require(_ARM, _ARMED, (_IDLE,))
            backend.s.save()
            yield lambda: require(_ARM, _ARMED)
            if entry['receipt'].get('completed') is False:
                words[_REQUEST] = _CANCEL
                require(_CANCEL, _CANCELLED, (_ARMED,))
            else:
                first, last = require(_ARM, _FINISHED, (_ARMED, _STARTED))
                proof.update(interrupted=False, startThread=first, stopThread=last)
        finally:
            words[_REQUEST] = _CLEAR
        require(_CLEAR, _IDLE, (_CANCELLED, _FINISHED))
        capability['sequence'] = sequence
        proof['restored'] = True
