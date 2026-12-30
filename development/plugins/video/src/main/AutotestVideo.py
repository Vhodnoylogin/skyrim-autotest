"""Autotest Video. A single owned game window per worker, no audio or desktop source."""
import argparse
import bisect
import ctypes
from ctypes import wintypes as W
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess as sp
import sys
import threading
import time

VERSION = '0.1.0'
NS = 1_000_000_000
HIDDEN = getattr(sp, 'CREATE_NO_WINDOW', 0)


def pin(path):
    path = Path(path).resolve(strict=True)
    with path.open('rb') as stream:
        return dict(path=str(path), sha256=hashlib.file_digest(stream, 'sha256').hexdigest())


def configure(args):
    if args.ffmpeg.name.lower() != 'ffmpeg.exe' or args.ffprobe.name.lower() != 'ffprobe.exe':
        raise ValueError('Provide paths to ffmpeg.exe and ffprobe.exe')
    if not (160 <= args.width <= 3840 and 90 <= args.height <= 2160 and not args.width % 2
            and not args.height % 2 and 1 <= args.fps <= 120 and 2 <= args.seconds <= 600
            and 1 <= args.mib <= 4096):
        raise ValueError('Check the frame rate, even output dimensions, duration and size limits in README.md')
    options = sp.check_output([str(args.ffmpeg.resolve(strict=True)), '-hide_banner', '-h', 'filter=gfxcapture'],
                              stderr=sp.STDOUT, timeout=10, creationflags=HIDDEN)
    if not all(s in options for s in (b'hwnd ', b'capture_cursor ', b'capture_border ', b'resize_mode ')):
        raise ValueError('This FFmpeg build lacks Windows Graphics Capture by HWND')
    cfg = dict(plugin=pin(__file__), ffmpeg=pin(args.ffmpeg), ffprobe=pin(args.ffprobe),
               fps=args.fps, width=args.width, height=args.height, codec=args.codec,
               maxSeconds=args.seconds, maxMiB=args.mib)
    print(json.dumps({'video_capture': cfg}, indent=2))


def bind(lib, name, restype, *argtypes):
    fun = getattr(lib, name)
    fun.restype = restype
    fun.argtypes = argtypes
    return fun


def child_job():
    """An unnamed, non-inheritable job contains this worker and every encoder/probe it starts."""
    size = ctypes.c_size_t
    u64 = ctypes.c_uint64

    class Limits(ctypes.Structure):
        _fields_ = [('time', u64 * 2), ('flags', W.DWORD), ('workingSet', size * 2),
                    ('count', W.DWORD), ('affinity', size), ('priority', W.DWORD),
                    ('scheduling', W.DWORD), ('io', u64 * 6), ('memory', size * 4)]
    if ctypes.sizeof(Limits) != 144:
        raise RuntimeError('The video worker requires 64-bit Python')
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    job = bind(k, 'CreateJobObjectW', W.HANDLE, W.LPVOID, W.LPCWSTR)(None, None)
    data = Limits()
    data.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    set_info = bind(k, 'SetInformationJobObject', W.BOOL, W.HANDLE, ctypes.c_int, W.LPVOID, W.DWORD)
    assign = bind(k, 'AssignProcessToJobObject', W.BOOL, W.HANDLE, W.HANDLE)
    current = bind(k, 'GetCurrentProcess', W.HANDLE)()
    if not job or not set_info(job, 9, ctypes.byref(data), ctypes.sizeof(data)) or not assign(job, current):
        raise ctypes.WinError(ctypes.get_last_error())
    return job  # the worker's process exit releases the last handle


class Source:
    def __init__(self, target):
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        u = ctypes.WinDLL('user32', use_last_error=True)
        pid, hwnd = target['pid'], target['hwnd']
        self.process = bind(k, 'OpenProcess', W.HANDLE, W.DWORD, W.BOOL, W.DWORD)(0x101000, False, pid)
        if not self.process:
            raise OSError('Cannot retain the game process')
        process_times = bind(k, 'GetProcessTimes', W.BOOL, W.HANDLE, *([ctypes.POINTER(W.FILETIME)] * 4))
        times = [W.FILETIME() for _ in range(4)]
        if not process_times(self.process, *[ctypes.byref(t) for t in times]):
            raise OSError('Cannot verify process creation')
        if (times[0].dwHighDateTime << 32 | times[0].dwLowDateTime) != target['birth']:
            raise ValueError('The game process changed')
        self.wait = bind(k, 'WaitForSingleObject', W.DWORD, W.HANDLE, W.DWORD)
        self.owner = bind(u, 'GetWindowThreadProcessId', W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
        self.visible = bind(u, 'IsWindowVisible', W.BOOL, W.HWND)
        self.minimized = bind(u, 'IsIconic', W.BOOL, W.HWND)
        self.client = bind(u, 'GetClientRect', W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
        self.pid, self.hwnd = pid, hwnd
        self.tid = self.owner(hwnd, None)
        self.size = self.dimensions()
        self.check()

    def dimensions(self):
        rect = W.RECT()
        if not self.client(self.hwnd, ctypes.byref(rect)) or min(rect.right, rect.bottom) <= 0:
            raise RuntimeError('No visible client area')
        return rect.right, rect.bottom

    def check(self):
        pid = W.DWORD()
        if (not self.tid or self.wait(self.process, 0) != 258 or not self.visible(self.hwnd)
                or self.minimized(self.hwnd) or self.owner(self.hwnd, ctypes.byref(pid)) != self.tid
                or pid.value != self.pid):
            raise RuntimeError('Lost the selected game window')
        if self.dimensions() != self.size:
            raise RuntimeError('Game window resized during recording')


def fit(size, width, height):
    """Scale on the GPU first. gfxcapture scale_aspect anchors padding at the top left."""
    w, h = size
    if w * height > h * width:
        return width, max(2, width * h // (2 * w) * 2)
    return max(2, height * w // (2 * h) * 2), height


def capture_command(cfg, hwnd, outfile, size):
    if type(hwnd) is not int or not 0 < hwnd < 2**64:
        raise ValueError('An explicit HWND is required')
    width, height = fit(size, cfg['width'], cfg['height'])
    graph = (f"gfxcapture=hwnd={hwnd}:capture_cursor=0:capture_border=0:display_border=0"
             f":max_framerate={cfg['fps']}:width={width}:height={height}"
             ":resize_mode=scale,hwdownload,format=bgra,format=yuv420p,"
             f"pad={cfg['width']}:{cfg['height']}:(ow-iw)/2:(oh-ih)/2,setsar=1,showinfo=checksum=0[v]")
    codec = (['-c:v', 'libx264', '-preset', 'veryfast', '-threads', '4', '-crf', '19']
             if cfg['codec'] == 'libx264' else ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '19'])
    return [cfg['ffmpeg']['path'], '-hide_banner', '-nostats', '-loglevel', 'info', '-n',
            '-filter_complex', graph, '-map', '[v]', '-an', '-sn', '-dn', *codec,
            '-bf', '0', '-fps_mode', 'vfr', '-enc_time_base', '1/90000',
            '-fs', str(cfg['maxMiB'] * 1048576), '-t', str(cfg['maxSeconds']),
            '-movflags', '+faststart', str(outfile)]


def stream_report(path, cfg, *, deadline):
    def run(cmd):
        return sp.check_output(cmd, timeout=max(.01, deadline-time.monotonic()),
                               stdin=sp.DEVNULL, stderr=sp.DEVNULL, creationflags=HIDDEN)

    info = json.loads(run([cfg['ffprobe']['path'], '-v', 'error',
                           '-show_entries', 'stream=codec_type,codec_name,width,height,nb_frames,duration:packet=pts_time',
                           '-of', 'json', str(path)]))
    stream, = info['streams']
    want = ('video', 'h264', cfg['width'], cfg['height'])
    if tuple(stream[k] for k in ('codec_type', 'codec_name', 'width', 'height')) != want:
        raise ValueError('Unexpected video stream')
    pts = [round(float(p['pts_time'])*NS) for p in info['packets']]
    duration = float(stream['duration'])
    if (len(pts) < 2 or int(stream['nb_frames']) != len(pts) or pts[0] != 0
            or any(a >= b for a, b in zip(pts, pts[1:])) or not math.isfinite(duration)
            or not pts[-1]/NS <= duration <= cfg['maxSeconds']+.1
            or not 0 < path.stat().st_size <= cfg['maxMiB'] * 1048576):
        raise ValueError('The recording is incomplete or exceeds the requested limits')
    # A low-rate, fully decoded preview catches black or static clips without retaining screenshots.
    sample = run([cfg['ffmpeg']['path'], '-nostdin', '-v', 'error', '-xerror', '-threads', '4',
                  '-i', str(path), '-map', '0:v:0', '-vf', 'fps=2,scale=64:36,format=gray',
                  '-an', '-c:v', 'rawvideo', '-f', 'rawvideo', '-'])
    quality = quality_report(sample)
    return dict(width=cfg['width'], height=cfg['height'], frames=len(pts), durationSeconds=duration,
                bytes=path.stat().st_size, codec='h264', sha256=pin(path)['sha256'], **quality), pts


def quality_report(raw):
    length = 64*36
    if len(raw) % length:
        raise ValueError('Partial preview frame')
    frames = [raw[i:i+length] for i in range(0, len(raw), length)]
    black = sum(max(f) <= 16 for f in frames)
    same = sum(a == b for a, b in zip(frames, frames[1:]))
    state = ('tooShort' if len(frames) < 2 else 'black' if black == len(frames)
             else 'static' if same == len(frames)-1 else 'ok')
    return dict(quality=state, previewFrames=len(frames), blackFrames=black, repeatedPairs=same)


class Clock:
    """Bracket capture times. The source subtracts its first QPC time from subsequent frames."""
    frame = re.compile(rb'showinfo.+\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:\s*([0-9.eE+-]+)')
    base = re.compile(rb'showinfo.+config in time_base:\s*(\d+)/(\d+)')

    def __init__(self):
        self.earliest = time.perf_counter_ns()
        self.latest = None
        self.count = 0
        self.observed = []
        self.arrivals = []
        self.time_base = None
        self.ready = threading.Event()
        self.error = None

    def track(self, stream):
        for line in stream:
            stamp = time.perf_counter_ns()
            if m := self.base.search(line):
                self.time_base = int(m[1]), int(m[2])
            m = self.frame.search(line)
            if m:
                if not self.time_base or int(m[1]) != self.count:
                    self.error = 'Video timestamps arrived out of order'
                    continue
                self.count += 1
                # Use the integer timestamp. Printed pts_time loses precision on long takes.
                pts = int(m[2])*self.time_base[0]*NS//self.time_base[1]
                self.observed.append(pts)
                self.arrivals.append(stamp)
                origin = stamp - pts
                self.latest = origin if self.latest is None else min(self.latest, origin)
                self.ready.set()
            elif b'Error' in line or b'failed' in line:
                self.error = line[-230:].decode('utf8', 'replace').strip()

    def check_packets(self, pts):
        # FFmpeg may receive q after showinfo sees the next input, before the encoder
        # accepts it. Verify every muxed timestamp, not just the two counters.
        tail = len(self.observed)-len(pts)
        if (tail not in (0, 1) or not pts or any(abs(a-b) > 6500 for a,b in zip(self.observed, pts))):
            raise ValueError(f'Captured and encoded timelines disagree ({len(self.observed)} / {len(pts)})')
        return tail

    def index(self, marks, pts):
        if self.latest is None or self.latest < self.earliest:
            raise ValueError('No verified capture timeline')
        for mark in marks:
            t = mark['monotonicNs']
            lower, upper = max(0, t-self.latest), max(0, t-self.earliest)
            mark['ptsRangeNs'] = [lower, upper]
            # Use the last frame already observed by the time of the mark, never a
            # later inferred capture. The WGC source is independent of game frames.
            last = bisect.bisect_right(self.arrivals, t)-1
            j = max(0, min(last, len(pts)-1))
            mark['beforeFirstObservation'] = last < 0
            mark.update(frameIndex=j, ptsNs=pts[j], afterLastFrame=lower > pts[-1])
        return dict(firstCaptureRangeNs=[self.earliest, self.latest], framesNs=pts, marks=marks)


def incoming(messages):
    try:
        with os.fdopen(os.dup(sys.stdin.fileno()), 'rb') as stream:
            for line in stream:
                messages.put(json.loads(line))
    finally:
        messages.put(None)


def reply(request, **fields):
    print(json.dumps({'id': request['id'], 'version': VERSION, **fields}, allow_nan=False), flush=True)


def finalize(process, reader, end):
    if process.poll() is None:
        process.stdin.write(b'q\n')
        process.stdin.flush()
    code = process.wait(timeout=max(.01, end-time.monotonic()))
    reader.join(timeout=max(.01, end-time.monotonic()))
    if code or reader.is_alive():
        raise RuntimeError('Encoder failed to finalize the video')


def record():
    job = child_job()
    inbox = queue.Queue(4)
    threading.Thread(target=incoming, args=(inbox,), daemon=True).start()
    start = inbox.get(timeout=20)
    if not start or start.get('op') != 'start':
        raise ValueError('Expected a start request')
    source = Source(start['target'])
    cfg = start['config']
    for tool in ('ffmpeg', 'ffprobe'):
        if pin(cfg[tool]['path']) != cfg[tool]:
            raise ValueError(f'{tool} changed after preflight')
    marks = [start['mark']]
    temp = Path('recording.partial.mp4')
    path = Path('recording.mp4')
    if any(p.exists() for p in (path, temp, Path('timeline.json'))):
        raise ValueError('A capture already exists')
    args = capture_command(cfg, source.hwnd, temp, source.size)
    source.check()
    clock = Clock()
    proc = sp.Popen(args, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.PIPE, creationflags=HIDDEN)
    reader = threading.Thread(target=clock.track, args=(proc.stderr,), daemon=True)
    reader.start()
    started = False
    try:
        while True:
            source.check()
            elapsed = (time.perf_counter_ns()-clock.earliest)/NS
            if proc.poll() is not None:
                raise RuntimeError(clock.error or 'Recording ended before stop or reached a limit')
            if elapsed >= cfg['maxSeconds'] or (temp.exists() and temp.stat().st_size >= cfg['maxMiB']*1048576):
                raise RuntimeError('Recording reached its configured limit')
            if not started:
                if elapsed > 10:
                    raise TimeoutError('No captured game frames')
                if clock.ready.wait(.03):
                    source.check()
                    started = True
                    reply(start, status='recording', hwnd=source.hwnd, encoderPid=proc.pid)
                continue
            try:
                request = inbox.get(timeout=.05)
            except queue.Empty:
                continue
            if request is None or request.get('op') == 'cancel':
                # Do not issue a successful receipt after a cancelled or lost run.
                return
            source.check()
            marks.append(request['mark'])
            if request['op'] == 'mark' and len(marks) <= 1001:
                reply(request, status='marked', index=len(marks)-1)
                continue
            if request['op'] != 'stop':
                raise ValueError('Unexpected command or mark limit')
            deadline = time.monotonic() + request['timeout']
            finalize(proc, reader, deadline)
            report, pts = stream_report(temp, cfg, deadline=deadline)
            if clock.error:
                raise ValueError(clock.error)
            report['unencodedTailFrames'] = clock.check_packets(pts)
            index = dict(version=VERSION, runId=start['run'], target=start['target'], clientSize=source.size,
                         name=start['name'], report=report, configHashes={k:cfg[k]['sha256']
                         for k in ('plugin', 'ffmpeg', 'ffprobe')}, **clock.index(marks, pts))
            with Path('timeline.json').open('x', encoding='utf-8') as f:
                json.dump(index, f, allow_nan=False, separators=(',', ':'))
            temp.rename(path)
            reply(request, status='stopped', marks=len(marks)-2, **report)
            return
    finally:
        if proc.poll() is None:
            try:
                finalize(proc, reader, time.monotonic()+3)
            except (OSError, RuntimeError, sp.TimeoutExpired):
                proc.kill()
                proc.wait(2)
        proc.stdin.close()
        proc.stderr.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    create = commands.add_parser('configure', help='Print a hash-pinned video_capture section')
    create.add_argument('--ffmpeg', type=Path, required=True)
    create.add_argument('--ffprobe', type=Path, required=True)
    create.add_argument('--width', type=int, default=1920)
    create.add_argument('--height', type=int, default=1080)
    create.add_argument('--fps', type=int, default=60)
    create.add_argument('--seconds', type=int, default=180)
    create.add_argument('--mib', type=int, default=512)
    create.add_argument('--codec', choices=('libx264','h264_nvenc'), default='libx264')
    commands.add_parser('stdio', help='Owned by the Autotest executor')
    args = parser.parse_args()
    try:
        if args.operation == 'configure':
            configure(args)
        else:
            record()
    except Exception as exc:
        print(json.dumps({'error': str(exc)[:400]}), flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
