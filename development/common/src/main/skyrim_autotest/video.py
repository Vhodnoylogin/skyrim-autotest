"""Host side of the optional recorder. No untrusted game or VFS imports."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time

VERSION = '0.1.0'
TOOLS = frozenset({'capture.video.start', 'capture.video.mark', 'capture.video.stop'})
_LIMITS = dict(fps=(1, 120), width=(160, 3840), height=(90, 2160), maxSeconds=(2, 600), maxMiB=(1, 4096))
_BINARIES = dict(plugin='AutotestVideo.py', ffmpeg='ffmpeg.exe', ffprobe='ffprobe.exe')
_SAFE_NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,59}')


def _pin(spec, basename):
    if (type(spec) is not dict or set(spec) != {'path', 'sha256'}
            or not isinstance(spec['path'], str) or not isinstance(spec['sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', spec['sha256'])):
        raise ValueError('Provide an absolute path and lowercase SHA-256 for ' + basename)
    path = Path(spec['path'])
    if (not path.is_absolute() or path.name.casefold() != basename.casefold() or
            path.is_symlink() or path.resolve(strict=True) != path or not path.is_file()):
        raise ValueError('Invalid video tool path for ' + basename)
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != spec['sha256']:
            raise ValueError(basename + ' differs from its approved hash')
    return path


def policy(value):
    if type(value) is not dict or set(value) != set(_LIMITS) | set(_BINARIES) | {'codec'}:
        raise ValueError('Use the configuration from AutotestVideo.py configure')
    for key, (low, high) in _LIMITS.items():
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError(f'{key} must be an integer in {low}..{high}')
    if value['width'] % 2 or value['height'] % 2 or value['codec'] not in ('libx264', 'h264_nvenc'):
        raise ValueError('Use even video dimensions and libx264 or h264_nvenc')
    for key, basename in _BINARIES.items():
        _pin(value[key], basename)
    return value


def validate(tool, args, config):
    if not (config or {}).get('video_capture'):
        raise ValueError('Recording requires the optional video_capture configuration')
    if tool not in TOOLS or type(args) is not dict:
        raise ValueError('Unknown video operation')
    if tool == 'capture.video.start':
        name = args.get('name')
        if set(args) != {'name'} or type(name) is not str or not _SAFE_NAME.fullmatch(name):
            raise ValueError('Choose a short recording name with letters, digits, hyphens or underscores')
    elif tool == 'capture.video.mark':
        if 'label' not in args or set(args) - {'label', 'checkpointId'} or any(
                type(v) is not str or not v.strip() or len(v) > 160 or not v.isprintable() for v in args.values()):
            raise ValueError('A video mark needs a printable label and may have a checkpointId')
    elif args:
        raise ValueError('Video stop takes no arguments')


def validate_sequence(steps, config):
    active = False
    names = set()
    for step in steps:
        tool = step['tool']
        if not tool.startswith('capture.video.'):
            continue
        args = step.get('args', {})
        validate(tool, args, config)
        if step.get('poll'):
            raise ValueError('Recording commands cannot be polled')
        if tool == 'capture.video.start':
            name = args['name'].casefold()
            if active or name in names:
                raise ValueError('Close each video before starting one with a new name')
            active = True
            names.add(name)
        elif not active:
            raise ValueError('A video mark or stop needs an active take')
        elif tool == 'capture.video.stop':
            active = False
    if active:
        raise ValueError('End each scripted recording with capture.video.stop')


def game_window(session):
    from . import native
    state = session.state
    cfg, game = state['configuration'], state['game']
    expected = 'SkyrimVR.exe' if cfg['game_edition'] == 'vr' else 'SkyrimSE.exe'
    if Path(game['path']) != Path(cfg['game']) / expected:
        raise ValueError('Recording requires the admitted game executable')
    windows = native.focus_owned(game, activate=False).get('ownedWindows') or []
    candidates = [w for w in windows if w['class'] in ('Skyrim Special Edition', 'Skyrim VR', 'SkyrimVR')]
    if len(candidates) != 1 or not native.alive(game):
        raise ValueError('Cannot identify one visible, owned Skyrim game window')
    return dict(pid=game['pid'], birth=game['birth'], hwnd=candidates[0]['hwnd'])


def _env(folder):
    env = {k:v for k, v in os.environ.items()
           if k.upper() in ('PATH', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'LOCALAPPDATA', 'PROGRAMDATA',
                            'USERPROFILE', 'PROGRAMFILES', 'COMMONPROGRAMFILES')}
    env.update(TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder))
    return env


def _read(stream, replies):
    try:
        while line := stream.readline(65537):
            if len(line) > 65536 or not line.endswith(b'\n'):
                return
            replies.put(json.loads(line))
    except (ValueError, OSError):
        pass
    finally:
        replies.put(None)


class Recording:
    def __init__(self, session, name, cfg):
        self.name, self.target = name, game_window(session)
        self.directory = session.dir / 'video' / ('take-' + name)
        if self.directory.resolve() != self.directory or not self.directory.is_absolute():
            raise ValueError('Recording directory escapes the managed run')
        self.directory.mkdir(parents=True, exist_ok=False)
        # Run an exact private copy in isolated mode. No imports from the MO2 profile.
        raw = Path(cfg['plugin']['path']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != cfg['plugin']['sha256']:
            raise ValueError('Video plugin changed after preflight')
        worker = self.directory / 'AutotestVideo.py'
        with worker.open('xb') as output:
            output.write(raw)
        self.seq = 0
        self.replies = queue.SimpleQueue()
        self.proc = subprocess.Popen(
            [sys.executable, '-I', '-B', '-S', '-u', '-X', 'utf8', str(worker), 'stdio'],
            cwd=self.directory, env=_env(self.directory), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.reader = threading.Thread(target=_read, args=(self.proc.stdout, self.replies), daemon=True)
        try:
            self.reader.start()
        except BaseException:
            self.proc.kill()
            self.proc.wait(timeout=3)
            self.proc.stdin.close()
            self.proc.stdout.close()
            raise

    def send(self, session, op, args, deadline):
        if game_window(session) != self.target:
            raise ValueError('Game window changed during recording')
        step = session.state.get('activeScenarioStep') or {}
        mark = dict(kind=op, monotonicNs=time.perf_counter_ns(), stepIndex=step.get('index'),
                    stepSection=step.get('section'), stepName=step.get('name'), **args)
        self.seq += 1
        packet = dict(id=self.seq, op=op, mark=mark, timeout=max(.01, deadline-time.monotonic()))
        if op == 'start':
            packet.update(name=self.name, run=session.state['id'], target=self.target,
                          config=session.state['configuration']['video_capture'])
        raw = (json.dumps(packet, allow_nan=False)+'\n').encode()
        if time.monotonic() >= deadline:
            raise TimeoutError('Video deadline elapsed')
        try:
            self.proc.stdin.write(raw)
            self.proc.stdin.flush()
        except BrokenPipeError:
            pass  # the worker may already have sent a terminal error
        try:
            response = self.replies.get(timeout=max(.001, deadline-time.monotonic()))
        except queue.Empty as exc:
            raise TimeoutError('Video worker exceeded the operation deadline') from exc
        if type(response) is dict and response.get('error'):
            raise RuntimeError(str(response['error'])[:400])
        expected = {'start':'recording', 'mark':'marked', 'stop':'stopped'}
        if (type(response) is not dict or response.get('id') != self.seq
                or response.get('version') != VERSION or response.get('status') != expected[op]):
            raise RuntimeError('The video worker did not confirm the requested action')
        if op == 'start' and response.get('hwnd') != self.target['hwnd']:
            raise RuntimeError('The video worker selected a different window')
        if op == 'stop':
            if self.proc.wait(timeout=max(.01, deadline-time.monotonic())):
                raise RuntimeError('Video worker failed during finalization')
            clip, timeline = self.directory/'recording.mp4', self.directory/'timeline.json'
            meta = json.loads(timeline.read_bytes())
            with clip.open('rb') as f:
                digest = hashlib.file_digest(f, 'sha256').hexdigest()
            if (meta['runId'] != session.state['id'] or meta['target'] != self.target or
                    digest != response['sha256'] or digest != meta['report']['sha256'] or
                    len(meta['framesNs']) != response['frames'] or len(meta['marks']) != self.seq):
                raise RuntimeError('Recording and timeline disagree')
            response.update(video=str(clip), timeline=str(timeline))
        return dict(response, name=self.name)

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
        self.reader.join(timeout=1)
        self.proc.stdout.close()


def cleanup(session):
    take = getattr(session, '_video_take', None)
    if take is None:
        return
    session._video_take = None
    take.close()
    session.log('video-interrupted', name=take.name, finalized=False)


def execute(session, tool, args, deadline):
    cfg = session.state['configuration']
    validate(tool, args, cfg)
    op = tool.rsplit('.', 1)[-1]
    take = getattr(session, '_video_take', None)
    if op == 'start':
        if take:
            raise ValueError('A recording is already in progress')
        take = session._video_take = Recording(session, args['name'], cfg['video_capture'])
    if take is None:
        raise ValueError('No active recording in this run')
    try:
        reply = take.send(session, op, args, deadline)
    except BaseException:
        cleanup(session)
        raise
    if op == 'stop':
        session._video_take = None
        take.close()
        session.state.setdefault('recordings', []).append(reply)
    return reply
