"""Read-only proof of the retained automatic SteamVR room-setup route.

Derived from the audited private-startup-09 parser. A proof identifies log
records, not process ownership, calibrated tracking, settlement or permission
to launch/close anything. Native identities remain the caller's responsibility.
"""
from datetime import datetime
import hashlib
import math
import ntpath
import os
from pathlib import Path
import re
import stat


class Refused(RuntimeError):
    pass


MONTHS = {name: number for number, name in enumerate(
    'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(), 1)}
LINE = re.compile(r'^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) ([A-Za-z]{3}) (\d{2}) (\d{4}) '
                  r'(\d{2}):(\d{2}):(\d{2})\.(\d{3}) \[Info\] - (.*)$')
CALIBRATION = re.compile(r'\[System\] Launching room setup, because calibration state was (\d{1,10})\.')
REQUEST = re.compile(r'\[OnMsg_LaunchApplication\( openvr\.tool\.steamvr_room_setup \)\] from (\d{1,10}): vrmonitor')
CONNECTED = re.compile(r'AppInfoManager\.ProcessConnected BEGIN (\d{1,10}) (.+) 1 (\S+)')
SCENE = re.compile(r'New Connect message from (.+) \(VRApplication_Scene\) \(Args: .*\) (\d{1,10})\s*')
DISCONNECTED = re.compile(r'Process (\d{1,10}): steamvr_room_setup disconnected(?: \(.*\))?')
TERMINAL = re.compile(r'(?:Sending Quit event to process|Killing process|Kill process) (\d{1,10}):?(.*)')
ROOM_KEY = 'openvr.tool.steamvr_room_setup'
ROOM_IMAGE = 'steamvr_room_setup.exe'
MAX_TEXT = 4 * 1024 * 1024
MAX_LINE = 64 * 1024


def _wall(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _pid(value):
    number = int(value)
    if not 0 < number <= 0xffffffff:
        raise Refused('Invalid SteamVR startup process number')
    return number


def fresh_lines(text, armed_wall, now_wall):
    """Read complete local-time records inside this exact startup wall boundary."""
    if (type(text) is not str or len(text) > MAX_TEXT or '\0' in text
            or not _wall(armed_wall) or not _wall(now_wall) or armed_wall > now_wall):
        raise Refused('Invalid or unbounded SteamVR startup log boundary')
    result, previous = [], None
    for raw in text.splitlines(keepends=True):
        if len(raw) > MAX_LINE:
            raise Refused('SteamVR startup log line exceeds its bound')
        if not raw.endswith('\n'):
            continue
        raw = raw[:-1].removesuffix('\r')
        match = LINE.fullmatch(raw)
        if not match:
            continue
        month, day, year, hour, minute, second, millisecond, message = match.groups()
        try:
            stamp = datetime(int(year), MONTHS[month], int(day), int(hour), int(minute),
                             int(second), int(millisecond) * 1000).timestamp()
        except (KeyError, ValueError, OverflowError, OSError) as error:
            raise Refused('Invalid SteamVR startup log timestamp') from error
        if stamp > now_wall:
            raise Refused('SteamVR startup log wall clock is in the future')
        if stamp < armed_wall:
            continue
        if previous is not None and stamp < previous:
            raise Refused('SteamVR startup log clock regressed')
        previous = stamp
        result.append((stamp, message, raw))
    return result


def room_proof(monitor_text, server_text, armed_wall, now_wall):
    """Return the exact known route, None while incomplete; never infer settlement."""
    monitor = fresh_lines(monitor_text, armed_wall, now_wall)
    server = fresh_lines(server_text, armed_wall, now_wall)
    calibration = [(stamp, int(m[1]), raw) for stamp, message, raw in monitor
                   if (m := CALIBRATION.fullmatch(message))]
    if any(code != 201 for _, code, _ in calibration):
        raise Refused('Only the evidenced automatic calibration201 route is supported')
    requests = [(stamp, _pid(m[1]), raw) for stamp, message, raw in server
                if (m := REQUEST.fullmatch(message))]
    connected, scene_identities = [], []
    identity, pending = None, False
    for stamp, message, raw in server:
        connection = CONNECTED.fullmatch(message)
        if connection:
            pid, path, app = connection.groups()
            if (app != ROOM_KEY or not ntpath.isabs(path) or
                    ntpath.basename(path).casefold() != ROOM_IMAGE):
                raise Refused('Another native scene connected before the owned SKSE launch')
            current = (_pid(pid), path.casefold())
            if identity is not None and (current != identity or not pending):
                raise Refused('Ambiguous or repeated fresh room-setup connection')
            identity, pending = current, False
            connected.append((stamp, current[0], path, raw))
        if '(VRApplication_Scene)' in message:
            scene = SCENE.fullmatch(message)
            if (not scene or not ntpath.isabs(scene[1]) or
                    ntpath.basename(scene[1]).casefold() != ROOM_IMAGE):
                raise Refused('Another native scene already exists before the owned SKSE launch')
            scene_identities.append((_pid(scene[2]), scene[1].casefold()))
        disconnected = DISCONNECTED.fullmatch(message)
        if disconnected and identity is not None:
            if _pid(disconnected[1]) != identity[0] or pending:
                raise Refused('Ambiguous fresh room-setup disconnect')
            pending = True
        terminal = TERMINAL.fullmatch(message)
        if terminal and any(name in terminal[2].casefold() for name in ('skyrimvr', 'skyrimse')):
            raise Refused('A Skyrim process was already present or displaced during startup')
        if terminal and identity is not None and _pid(terminal[1]) == identity[0]:
            raise Refused('Room setup already ended or was displaced before SKSE dispatch')
    if len(calibration) > 1 or len(requests) > 1:
        raise Refused('Ambiguous or repeated fresh room-setup transition')
    if identity is not None and any(scene != identity for scene in scene_identities):
        raise Refused('Another native scene identity appeared before the owned SKSE launch')
    # Even a previously complete proof cannot hide an incomplete newer log line.
    if ((monitor_text and not monitor_text.endswith('\n')) or
            (server_text and not server_text.endswith('\n'))):
        return None
    if not calibration or not requests or not connected:
        return None
    cal, request, connection = calibration[0], requests[0], connected[-1]
    if cal[0] > connected[0][0] or request[0] > connected[0][0]:
        raise Refused('Room setup connection precedes the fresh automatic dispatch decision')
    pid = connection[1]
    records = [cal[2], request[2], connection[3]]
    return {'calibrationState': 201, 'vrmonitorPid': request[1], 'roomPid': pid,
            'roomPath': connection[2], 'connectedAt': connection[0], 'records': records,
            'recordSha256': hashlib.sha256('\n'.join(records).encode()).hexdigest(),
            **({'pendingDisconnect': True} if pending else {})}


def _key(value):
    return value.st_dev, value.st_ino


def _coherent(stream, path):
    current = os.fstat(stream.fileno())
    if not stat.S_ISREG(current.st_mode) or _key(current) != _key(path.stat()):
        raise Refused('SteamVR startup log handle no longer names the current regular file')
    return current


class LogTail:
    """Bounded current-startup append reader, allowing one detected log rotation.

    read() retains partial trailing bytes, so room_proof can wait for their complete
    line rather than accepting an older proof. Pre-arm bytes and a pre-arm partial
    line are excluded. Handle/path identities and each observed prefix are checked.
    """
    LIMIT = MAX_TEXT

    def __init__(self, path):
        self.path = Path(path)
        self.key, self.offset, self.anchor, self.data = None, 0, b'', b''
        self.rotations, self._skip_fragment, self._observed = 0, False, 0
        try:
            with self.path.open('rb') as stream:
                before = _coherent(stream, self.path)
                self.key, self.offset = _key(before), before.st_size
                stream.seek(max(0, self.offset - 128))
                self.anchor = stream.read(min(128, self.offset))
                if len(self.anchor) != min(128, self.offset):
                    raise Refused('SteamVR startup log changed while arming')
                self._skip_fragment = bool(self.offset and not self.anchor.endswith(b'\n'))
                _coherent(stream, self.path)
        except FileNotFoundError:
            if self.key is not None:
                raise Refused('SteamVR startup log disappeared while arming') from None

    def read(self):
        try:
            stream = self.path.open('rb')
        except FileNotFoundError:
            if self.key is not None:
                raise Refused('SteamVR startup log disappeared during observation') from None
            return ''
        with stream:
            before = _coherent(stream, self.path)
            stream.seek(max(0, self.offset - len(self.anchor)))
            same_anchor = stream.read(len(self.anchor)) == self.anchor
            if self.key is not None and (_key(before) != self.key or before.st_size < self.offset or not same_anchor):
                self.rotations += 1
                if self.rotations > 1:
                    raise Refused('SteamVR log rotated repeatedly during one startup')
                self.offset, self.anchor, self.data = 0, b'', b''
                self._skip_fragment, self._observed = False, 0
            stream.seek(self.offset)
            extra = stream.read(self.LIMIT - self._observed + 1)
            if self._observed + len(extra) > self.LIMIT:
                raise Refused('SteamVR startup log observation bound exceeded')
            # The same open handle must return the identical captured prefix.
            stream.seek(self.offset)
            if stream.read(len(extra)) != extra:
                raise Refused('SteamVR startup log bytes changed during observation')
            after = _coherent(stream, self.path)
            if _key(after) != _key(before) or after.st_size < self.offset + len(extra):
                raise Refused('SteamVR startup log changed during observation')
            new_offset = self.offset + len(extra)
            stream.seek(max(0, new_offset - 128))
            anchor = stream.read(min(128, new_offset))
            if len(anchor) != min(128, new_offset):
                raise Refused('SteamVR startup log tail changed during observation')
            _coherent(stream, self.path)
            self.key, self.offset, self.anchor = _key(after), new_offset, anchor
            self._observed += len(extra)
            self.data += extra
            if self._skip_fragment:
                end = self.data.find(b'\n')
                if end < 0:
                    return ''
                self.data = self.data[end + 1:]
                self._skip_fragment = False
            return self.data.decode('utf-8', errors='replace')
