"""Dispose only new, process-attributed SKSE logs after collection and restoration."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import time

from . import launch_lineage, skse_log_win32
from .collected_fault import crash_owner
from .editions import target
from .exit_projection import process_identity, terminal_exit_observation


_EPOCH = 116444736000000000
_LIMIT = 64 * 1024 * 1024
_REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
_LOG = re.compile(r'[^/\\:<>"|?*\x00-\x1f]*\.log', re.I)


def _require(test, reason):
    if not test:
        raise ValueError(reason)


def _identity(info):
    _require(info.st_ino and not getattr(info, 'st_file_attributes', 0) & _REPARSE,
             'link or unavailable file identity')
    return [info.st_dev, info.st_ino]


def _directory(root):
    _require(root.is_absolute() and root.resolve(strict=True) == root, 'unverified directory')
    for part in [*reversed(root.parents), root]:
        info = part.lstat()
        _require(stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & _REPARSE,
                 'unsafe directory component')
    return _identity(info)


def _regular(info):
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'not a private regular file')
    return _identity(info)


def _names(root):
    with os.scandir(root) as rows:
        for row in rows:
            if row.name.casefold().endswith('.log'):
                yield row.name


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def start(session):
    """One baseline per attempt, before setup, never reconstructed during recovery."""
    state = session.state
    config = state['configuration']
    if ('skse_logs' not in config or os.name != 'nt'
            or 'skseLogBaseline' in state or 'skseLogCleanup' in state):
        return
    try:
        root = Path(config['skse_logs'])
        _require(root.name.casefold() == 'skse', 'unexpected SKSE log directory')
        baseline = dict(run=state['id'], root=str(root), parent=_directory(root.parent),
                        existing={}, startedNs=time.time_ns())
        try:
            baseline['directory'] = _directory(root)
        except FileNotFoundError:
            baseline['directory'] = None
        else:
            for name in _names(root):
                existing = baseline['existing']
                _require(len(existing) < 4096 and name.casefold() not in existing, 'ambiguous inventory')
                info = (root / name).lstat()
                existing[name.casefold()] = [info.st_dev, info.st_ino]
            _require(baseline['directory'] == _directory(root), 'directory changed during inventory')
        state['skseLogBaseline'] = baseline
        state['skseLogBaselineSha256'] = _digest(baseline)
    except (OSError, ValueError, RuntimeError) as error:
        state['skseLogCleanup'] = dict(status='skipped', reason=str(error))


def _root(state):
    baseline = state['skseLogBaseline']
    root = Path(state['configuration']['skse_logs'])
    _require(baseline['run'] == state['id'] and baseline['root'] == str(root)
             and _digest(baseline) == state['skseLogBaselineSha256']
             and root.name.casefold() == 'skse' and _directory(root.parent) == baseline['parent'],
             'invalid SKSE baseline')
    directory = _directory(root)
    if baseline['directory'] is None:
        _require(_created(root.lstat()) >= baseline['startedNs'], 'unverified new directory')
    else:
        _require(directory == baseline['directory'], 'SKSE directory changed')
    return root


def _created(info):
    return getattr(info, 'st_birthtime_ns', info.st_ctime_ns)


def observe(session):
    """Corroborate ordinary logs while an admitted game still has them open for writing."""
    state = session.state
    game = state.get('game')
    if not state.get('skseLogBaseline') or not game or state.get('restoringFiles'):
        return
    from . import native
    try:
        root = _root(state)
        if not native.alive(game):
            return
        existing = state['skseLogBaseline']['existing']
        found = {}
        for name in _names(root):
            if name.casefold() in existing or not _LOG.fullmatch(name):
                continue
            path = root / name
            try:
                info = path.lstat()
                identity = _regular(info)
                if (_created(info) >= (game['birth'] - _EPOCH) * 100
                        and skse_log_win32.game_writer(path, info, game['pid'])):
                    found[name] = dict(game=game, file=identity, createdNs=_created(info))
            except (OSError, ValueError, AttributeError):
                continue
        if found and state.get('game') == game and native.alive(game):
            state.setdefault('skseLogWriters', {}).update(found)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        return  # Lack of a witness always leaves ordinary logs in place.


def _lifetimes(state):
    """Admitted games and already-closed children with exact retained handle exits."""
    config = state['configuration']
    expected = Path(config['game']) / target(config)['executable']
    for scope in [state, *state.get('gameRestartHistory', [])]:
        record = scope.get('launchLineage', {})
        if record.get('runId') != state['id']:
            continue
        if record.get('status') == 'recorded' and record.get('closedProcessProof'):
            game, end, code = launch_lineage.closed_log_lifetime(state, scope)
            if (Path(game['path']) == expected and type(code) is int and 0 < code <= 0xffffffff
                    and game['birth'] < end):
                yield game, (game['birth'] - _EPOCH) * 100, (end - _EPOCH) * 100, code
            continue
        if record.get('status') != 'admitted':
            continue
        certificate = record['certificate']
        game = certificate['finalNative']['game']
        bound = certificate['proof']['game']
        if (certificate.get('noRestartOrReplay') is not True or not process_identity(game)
                or not process_identity(bound) or Path(game['path']) != expected
                or Path(bound['path']) != expected or (game['pid'], game['birth']) != (bound['pid'], bound['birth'])
                or not any(row['role'] == 'game' and row['identity'] == game for row in state['owned'])):
            continue
        exit_row = terminal_exit_observation(state.get('gameProcessObservations'), game) or {}
        end = exit_row.get('exactExitFiletime')
        if type(end) is int and game['birth'] < end < 2**64:
            yield game, (game['birth'] - _EPOCH) * 100, (end - _EPOCH) * 100, exit_row['exitCode']


def _read(path, expected, size=None):
    info = path.lstat()
    _regular(info)
    _require(0 <= info.st_size <= _LIMIT and (size is None or info.st_size == size),
             'invalid evidence size')
    with path.open('rb') as stream:
        _require(os.path.samestat(info, os.fstat(stream.fileno())), 'evidence changed during open')
        data = stream.read(info.st_size + 1)
    _require(len(data) == info.st_size and hashlib.sha256(data).hexdigest() == expected,
             'evidence digest mismatch')
    return data


def _remove(state, root, evidence, entry, games):
    name, size, digest = entry['name'], entry['bytes'], entry['sha256']
    path = root / name
    snap = entry['snapshot']
    _require(entry['source'] == str(path)
             and snap['directoryIdentity'] == _identity(root.lstat())
             and snap['mode'] == 'two-pass-verified-prefix' and snap['prefixSha256'] == digest
             and snap['singleLink'] is True and snap['tailOutsideSnapshot'] is False
             and snap['byteStart'] == 0 and snap['byteEndExclusive'] == size == snap['sourceSizeAtOpen']
             == snap['sourceSizeAfterVerification'] == snap['sourceSizeAtPathRecheck'],
             'incomplete or unbound snapshot')
    identity = [snap['fileIdentity']['device'], snap['fileIdentity']['inode']]
    _require(identity not in state['skseLogBaseline']['existing'].values(), 'pre-existing file identity')
    start, last = snap['createdNs'], snap['modifiedNs']
    matches = [row for row in games if row[1] <= start <= last <= row[2]]
    _require(len(matches) == 1 and start >= state['skseLogBaseline']['startedNs'], 'outside one owned lifetime')
    game, birth, end, code = matches[0]
    witness = state.get('skseLogWriters', {}).get(name)
    writer = witness == dict(game=game, file=identity, createdNs=start)
    _require(entry['fresh'] is True or (writer and entry.get('earlierGame') is True
             and any(scope.get('beforeGame') == game for scope in state.get('gameRestartHistory', []))),
             'no matching collection interval')
    crash = name.casefold().startswith('crash-')
    _require(writer or (crash and code != 0), 'no verified game writer')
    data = _read(evidence / name, digest, size)
    if crash:
        _require(crash_owner(data, name, state['configuration']['game_edition'], game['pid'], birth, end),
                 'CrashLogger header, timestamp, edition or PID mismatch')

    def check(info):
        _require(_regular(info) == identity and info.st_size == size
                 and info.st_mtime_ns == last and _created(info) == start, 'source metadata changed')

    def verify(stream):
        check(os.fstat(stream.fileno()))
        _require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest, 'source digest changed')
        check(os.fstat(stream.fileno()))
        check(path.lstat())
        _require(root == _root(state) and snap['directoryIdentity'] == _identity(root.lstat()),
                 'source directory changed')

    check(path.lstat())
    skse_log_win32.remove_verified(path, verify)
    return dict(name=name, bytes=size, sha256=digest, pid=game['pid'], writerObserved=writer,
                basis='crash-logger' if crash else 'observed-writer')


def finish(session):
    """Best effort. Incomplete proof preserves the source and never changes a verdict."""
    state = session.state
    if 'skseLogBaseline' not in state or 'skseLogCleanup' in state:
        return
    report = dict(status='skipped', existing=0, removed=[], preserved=[])
    state['skseLogCleanup'] = report
    try:
        checkpoint = state['finalCollectionCheckpoint']
        _require(session.dir.name == state['id'] and state.get('restoringFiles') is True
                 and state.get('collectionComplete') is True and checkpoint['collectionComplete'] is True
                 and checkpoint.get('collectionErrors') == [] and state.get('restoreErrors') == []
                 and state.get('collectionErrors') == [],
                 'incomplete restoration or collection')
        root = _root(state)
        evidence = session.dir / 'evidence'
        _directory(evidence)
        entries = json.loads(_read(evidence / 'manifest.json', checkpoint['manifestSha256']))
        rows = [row for row in entries if row['kind'] == 'skse-log']
        names = {row['name'].casefold() for row in rows if _LOG.fullmatch(row['name'])}
        _require(len(names) == len(rows), 'invalid or duplicate SKSE log names')
        games = list(_lifetimes(state))
        for row in rows:
            name = row['name']
            if name.casefold() in state['skseLogBaseline']['existing']:
                report['existing'] += 1
                continue
            try:
                report['removed'].append(_remove(state, root, evidence, row, games))
            except (OSError, ValueError, TypeError, KeyError, RuntimeError, OverflowError) as error:
                report['preserved'].append(dict(name=name, reason=str(error)))
        report['status'] = 'complete' if not report['preserved'] else 'partial'
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError) as error:
        report['reason'] = str(error)
    session.log('skse-log-cleanup', **report)
