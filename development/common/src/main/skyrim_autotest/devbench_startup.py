"""Read-only startup admission for one coherent owned DevBench observation.

Runtime files publish a port, not a boot identity. Two health observations must
therefore retain the exact game identity, endpoint and observed file generation.
This is a bracketed observation, not an atomic endpoint/process lifetime claim.
"""
import copy
import hashlib
import json
import ntpath
import os
from pathlib import Path
import stat
import time

from .mo2_profile import _file_id, _metadata
from .numeric import finite


LIMIT = 64 * 1024


def _identity(game):
    if (not isinstance(game, dict) or type(game.get('pid')) is not int or
            not 0 < game['pid'] <= 0xffffffff or type(game.get('birth')) is not int or
            game['birth'] <= 0 or type(game.get('path')) is not str or not game['path']):
        raise ValueError('Malformed owned game identity')
    return {key: game[key] for key in ('pid', 'birth', 'path')}


def _regular(info):
    return stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400


class _Missing(FileNotFoundError):
    """No file at the first lookup, distinct from a race during verification."""


class _OutsideLaunch(ValueError):
    def __init__(self, earlier):
        self.earlier = earlier
        detail = 'predates launch' if earlier else 'timestamp is in the future'
        super().__init__('Runtime discovery is outside this launch boundary: ' + detail)


def _runtime(path, launched, now):
    try:
        selected = path.lstat()
    except FileNotFoundError as error:
        raise _Missing(*error.args) from error
    if not _regular(selected):
        raise ValueError('Runtime discovery is not an unlinked regular file')
    with path.open('rb', buffering=0) as stream:
        before = os.fstat(stream.fileno())
        if not _regular(before) or _metadata(before) != _metadata(selected) or before.st_size > LIMIT:
            raise ValueError('Runtime discovery changed or exceeds its bound')
        if before.st_mtime < launched or before.st_mtime > now:
            raise _OutsideLaunch(before.st_mtime < launched)
        raw = stream.read(LIMIT + 1)
        stream.seek(0)
        if len(raw) > LIMIT or stream.read(LIMIT + 1) != raw:
            raise ValueError('Runtime discovery bytes changed during observation')
        after, current = os.fstat(stream.fileno()), path.lstat()
        if (not _regular(current) or _metadata(after) != _metadata(before) or
                _metadata(current) != _metadata(before) or len(raw) != before.st_size):
            raise ValueError('Runtime discovery handle/path generation changed')
    from .storage import json_checks
    value = json.loads(raw.decode('utf-8'), **json_checks('Duplicate runtime discovery field', None))
    port = value.get('port') if isinstance(value, dict) else None
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Runtime discovery port is not a bounded integer')
    return {'path': str(path), 'port': port,
            'fileIdentity': {'device': before.st_dev, 'inode': before.st_ino},
            'mtimeNs': before.st_mtime_ns, 'creationNs': _metadata(before)[-1],
            'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def wait_for_dispatch(session, deadline, *, request, native):
    """Pace the first read only. A rendering listener cannot attest SKSE task readiness."""
    from .session_guard import Blocked
    startup = session.state.get('devbenchStartup', {})
    samples = startup.get('healthSamples')
    if not samples or samples[-1].get('lastTaskFrame') != -1:
        return  # Already executing tasks or an older listener without queue telemetry.
    initial = samples[-1]
    game, port = session.state['game'], session.state['port']
    previous = initial['frame']
    start = time.monotonic()
    advancing = None
    count = 0
    while (remaining := deadline - time.monotonic()) > 0:
        if not native.alive(game):
            raise Blocked('Owned game disappeared while waiting for the first SKSE task')
        health = request(port, 'api/health', timeout=min(3, remaining))
        count += 1
        now = time.monotonic()
        if now >= deadline:
            break
        if (not isinstance(health, dict) or health.get('ok') is not True
                or health.get('pid') != game['pid'] or health.get('port') != port
                or health.get('exe') != initial['exe'] or health.get('vr') is not initial['vr']
                or not native.alive(game)):
            raise Blocked('DevBench identity changed before the first SKSE task')
        frame, last, pending = (health.get(k) for k in ('frame', 'lastTaskFrame', 'pendingTasks'))
        if (type(frame) is not int or not previous <= frame <= 0xffffffffffffffff
                or type(last) is not int or last < -1 or type(pending) is not int or pending < 0):
            raise Blocked('DevBench startup frame or task telemetry regressed or is malformed')
        # Cold SE and VR render for seconds before the main loop pumps SKSE.
        # lastTaskFrame remains -1 until the first request actually completes.
        # Give a loaded, advancing listener a settling window within the existing
        # deadline. Only a successful inspect(state) below can prove readiness.
        if pending or not health.get('lastLifecycle'):
            advancing = None
        elif frame > previous and advancing is None:
            advancing = now
        if pending == 0 and (last >= 0 or (advancing is not None and frame > previous
                                          and now - advancing >= 4)):
            session.log('task-queue-probe-window', samples=count, frame=frame,
                        lastTaskFrame=last, elapsedSeconds=round(now - start, 3))
            return
        previous = frame
        time.sleep(min(.25, deadline - now))
    raise Blocked('DevBench listener did not advance after data loading before the SKSE probe')


class Admission:
    """Poll existing discovery files; never attach or mutate session game/port.

    None means no qualifying observation yet, including an elapsed deadline.
    last_errors contains bounded diagnostics from the latest poll. A regressed
    counter remains unavailable for that exact binding until its file generation
    or full owned process identity changes.
    """
    def __init__(self, session, candidates, selected, *, request, native, deadline):
        if not finite(deadline):
            raise ValueError('DevBench startup needs a finite monotonic deadline')
        if (not isinstance(selected, dict) or selected.get('edition') not in ('se', 'vr') or
                selected.get('executable') != ('SkyrimVR.exe' if selected['edition'] == 'vr' else 'SkyrimSE.exe')):
            raise ValueError('DevBench startup requires an exact selected game target')
        self.session, self.request, self.native = session, request, native
        self.selected, self.deadline = dict(selected), deadline
        self.run = copy.deepcopy(session.state.get('id'))
        self.launch = copy.deepcopy(session.state.get('launchIntents', {}).get('game'))
        if not isinstance(self.launch, dict) or not finite(self.launch.get('at')):
            raise ValueError('DevBench startup requires the retained game launch intent')
        self.candidates = []
        for index, candidate in enumerate(candidates):
            if index >= 64:
                raise ValueError('Too many DevBench discovery candidates')
            path = Path(candidate).absolute()
            if path not in self.candidates:
                self.candidates.append(path)
            if len(self.candidates) > 64:
                raise ValueError('Too many DevBench discovery candidates')
        self._previous, self._regressed = {}, set()
        self.last_errors, self.polls = [], 0
        self._counts = dict(candidateReads=0, missing=0, predatesLaunch=0, futureTimestamp=0,
                            coherentFiles=0, healthRequests=0, boundSamples=0,
                            stationaryPairs=0, frameRegressions=0)

    def failure(self):
        """Summarize the furthest observed boundary, never infer a hang from age."""
        c = self._counts
        if c['boundSamples']:
            point = 'no-advancing-pair'
        elif c['healthRequests']:
            point = 'no-bound-health'
        elif c['coherentFiles']:
            point = 'no-health-request'
        elif c['candidateReads'] and c['predatesLaunch'] == c['candidateReads']:
            point = 'only-prelaunch-files'
        else:
            point = 'no-coherent-runtime'
        return {'polls': self.polls, 'lastErrors': self.last_errors[:8],
                'boundary': point, 'counts': dict(c)}

    def _current(self):
        return (self.session.state.get('id') == self.run and
                self.session.state.get('launchIntents', {}).get('game') == self.launch)

    def _games(self):
        result = []
        for row in self.session.state.get('owned', []):
            if not isinstance(row, dict) or row.get('role') != 'game':
                continue
            try:
                game = _identity(row.get('identity'))
            except ValueError:
                continue
            if (ntpath.basename(game['path']).casefold() == self.selected['executable'].casefold()
                    and game not in result and self.native.alive(game)):
                result.append(game)
        return result

    def poll(self):
        accepted = self._poll_health()
        state = self.session.state
        if accepted and state.get('configuration', {}).get('bridge_environment'):
            from . import bridge_readiness
            game = accepted['game']
            accepted['evidence']['gameVersionProof'] = bridge_readiness.game_target(state, game)
            if self._games() != [game] or not self._current() or time.monotonic() >= self.deadline:
                raise ValueError('Game identity or deadline changed while binding its runtime version')
        return accepted

    def _poll_health(self):
        self.last_errors, self.polls = [], self.polls + 1
        if time.monotonic() >= self.deadline or not self._current():
            self._previous.clear()
            return None
        valid, physical = {}, set()
        for path in self.candidates:
            source = str(path)
            try:
                if time.monotonic() >= self.deadline:
                    break
                self._counts['candidateReads'] += 1
                try:
                    discovery = _runtime(path, self.launch['at'], time.time())
                except _Missing:
                    self._counts['missing'] += 1
                    raise
                except _OutsideLaunch as error:
                    self._counts['predatesLaunch' if error.earlier else 'futureTimestamp'] += 1
                    raise
                self._counts['coherentFiles'] += 1
                file_id = tuple(discovery['fileIdentity'].values())
                if file_id in physical:
                    continue
                physical.add(file_id)
                games = self._games()
                if len(games) != 1:
                    raise ValueError('DevBench startup requires exactly one live owned game')
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._counts['healthRequests'] += 1
                health = self.request(discovery['port'], 'api/health', timeout=min(3, remaining))
                if (not isinstance(health, dict) or health.get('ok') is not True or
                        type(health.get('pid')) is not int or type(health.get('port')) is not int or
                        health['port'] != discovery['port'] or
                        health.get('exe') != self.selected['executable'] or
                        type(health.get('vr')) is not bool or health['vr'] != (self.selected['edition'] == 'vr') or
                        type(health.get('frame')) is not int or not 0 <= health['frame'] <= 0xffffffffffffffff):
                    raise ValueError('DevBench health identity or frame is malformed')
                matching = [game for game in games if game['pid'] == health['pid']]
                if len(matching) != 1:
                    raise ValueError('DevBench health does not identify one exact owned game')
                game = matching[0]
                after = _runtime(path, self.launch['at'], time.time())
                if (after != discovery or self._games() != [game] or not self._current() or
                        time.monotonic() >= self.deadline):
                    raise ValueError('DevBench startup binding changed across health observation')
                key = ((game['pid'], game['birth'], game['path']), discovery['port'], file_id,
                       discovery['mtimeNs'], discovery['creationNs'], discovery['bytes'], discovery['sha256'])
                if key in self._regressed:
                    raise ValueError('DevBench startup frame regressed for this binding')
                self._counts['boundSamples'] += 1
                sample = {'game': game, 'runtimeFile': discovery, 'health': copy.deepcopy(health),
                          'observedAt': time.time(), 'poll': self.polls, 'binding': key}
                previous = self._previous.get(source)
                if previous and previous['binding'] == key:
                    if health['frame'] < previous['health']['frame']:
                        self._regressed.add(key)
                        self._counts['frameRegressions'] += 1
                        raise ValueError('DevBench startup frame regressed for this binding')
                    if health['frame'] == previous['health']['frame']:
                        self._counts['stationaryPairs'] += 1
                    if health['frame'] > previous['health']['frame']:
                        return {'game': copy.deepcopy(game), 'port': discovery['port'],
                                'evidence': {'launch': copy.deepcopy(self.launch),
                                    'runtimeFile': discovery, 'healthSamples': [previous['health'], copy.deepcopy(health)],
                                    'observedAt': [previous['observedAt'], sample['observedAt']],
                                    'polls': [previous['poll'], self.polls],
                                    'basis': 'same owned process, endpoint and coherent runtime-file generation across two health observations; not an atomic lifetime guarantee'}}
                valid[source] = sample
            except (OSError, ValueError, KeyError, RuntimeError) as error:
                self.last_errors.append({'path': source, 'error': str(error)[:512]})
        self._previous = valid
        return None
