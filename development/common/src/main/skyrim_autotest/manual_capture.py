"""One announced PNG from a host-selected game. No launch, desktop, hotkey or native fallback."""
import hashlib
from pathlib import Path
import re
import secrets
import subprocess
import time

from . import capture_artifact, local_endpoint, native
from .api_contract import require_devbench_release
from .capture_events import VR_PNG_PROVIDER
from .command_bus import external_path
from .editions import TARGETS
from .storage import atomic, locked, sha


def _named_provider(value):
    return (type(value) is str and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value) is not None
            and value.casefold() not in {'auto', 'native', 'providers', 'extensions'})


def _select_provider(discovery, requested):
    registered = discovery.get('providers') if type(discovery) is dict else None
    if type(registered) is not list or any(type(name) is not str for name in registered):
        raise ValueError('DevBench did not return a valid capture provider registry')
    eligible = {name for name in registered if _named_provider(name)}
    if requested is not None:
        if requested not in eligible:
            raise ValueError('Requested DevBench capture provider is not registered')
        return requested
    if len(eligible) != 1:
        raise ValueError('Assisted capture needs one named DevBench renderer or an explicit --provider')
    return next(iter(eligible))


def capture(folder, identifier, guard, call, say, *, game_root, provider=None, window=None):
    folder, game_root = Path(folder).resolve(), Path(game_root).resolve(strict=True)
    if not game_root.is_dir() or folder.is_relative_to(game_root):
        raise ValueError('Assisted screenshot output must be outside the game directory')
    if provider is not None and (not _named_provider(provider) or window is not None):
        raise ValueError('Assisted capture requires a named DevBench renderer')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', identifier):
        raise ValueError('Invalid unique screenshot request ID')
    with locked(folder):
        bundle = folder / identifier
        bundle.mkdir()  # Existing/uncertain request never replays a screenshot.
        report = dict(id=identifier, startedAt=time.time(), status='preparing',
                      foregroundChanged=False, visualContentVerified=False)
        report_file = bundle / 'capture-receipt.json'
        atomic(report_file, report)
        try:
            guard()
            if window is not None:
                window.verify()
                report.update(source='game-window', hwnd=window.hwnd)
            else:
                discovery = call({'kind': 'providers'})
                selected = _select_provider(discovery, provider)
                report.update(providerDiscovery=discovery, selectedProvider=selected)
            say('Сейчас будет скриншот. Три, два, один. Снимаю.')
            report['countdownCompletedAt'] = time.time()
            guard()
            report['status'] = 'capture_requested'
            atomic(report_file, report)
            if window is not None:
                image = bundle / (identifier + '.png')
                window.save(image)
            else:
                image = _render(call, bundle, identifier, selected, report)
            data = capture_artifact.read(image, bundle)
            info = capture_artifact.image_info(data)
            if info['format'] != 'png':
                raise ValueError('Expected a complete PNG')
            if window is None:
                size = report['providerReceipt'].get('bytes')
                if type(size) is not int or size != len(data):
                    raise ValueError('External PNG bytes differ from the renderer receipt')
            guard()
            report.update(status='file_verified', image=str(image), bytes=len(data),
                          sha256=hashlib.sha256(data).hexdigest(), imageInfo=info,
                          captureFileVerified=True, finishedAt=time.time())
        except Exception as error:
            report.update(status='unavailable_or_uncertain', reason=str(error),
                          captureFileVerified=False, finishedAt=time.time())
            atomic(report_file, report)
            raise
        atomic(report_file, report)
        return report


def _render(call, bundle, identifier, selected, report):
    # The original VR renderer explicitly requires an event and a pre-UI frame.
    original = selected == VR_PNG_PROVIDER
    args = dict(kind=selected, allowNative=False, excludeUi=original, allowTimeScale=not original,
                checkpointId=identifier, recording='assisted', variant='manual',
                outDir=str(bundle), resolveRealPath=True, timeoutMs=8000)
    if original:
        args.update(requireProviderEvent=True, runId=secrets.randbelow(2**31 - 1) + 1)
    receipt = call(args)
    report['providerReceipt'] = receipt
    if (type(receipt) is not dict or receipt.get('ok') is not True
            or receipt.get('provider') != selected or receipt.get('checkpointId') != identifier
            or 'sourcePath' in receipt or type(receipt.get('degraded', [])) is not list
            or 'nativeFallback' in receipt.get('degraded', [])
            or original and (receipt.get('readyBy') != 'event' or receipt.get('uiExcluded') is not True
                             or receipt.get('runId') != args['runId'])):
        raise ValueError('Named DevBench renderer did not confirm this capture')
    image = bundle / 'assisted' / 'manual' / (identifier + '.png')
    for field in ('path', 'realPath'):
        if field == 'realPath' and field not in receipt:
            continue
        reported = receipt.get(field)
        if type(reported) is not str or not Path(reported).is_absolute() or Path(reported).resolve() != image:
            raise ValueError('Renderer did not report the expected external PNG path')
    if receipt.get('file') != image.name:
        raise ValueError('Renderer did not report the expected PNG filename')
    return image


class _Window:
    """Only the exact game mirror HWND named in the private session file."""

    def __init__(self, game, settings):
        if (type(settings) is not dict or set(settings) != {'hwnd', 'ffmpeg', 'sha256'}
                or type(settings['hwnd']) is not int or not 0 < settings['hwnd'] < 2**64
                or type(settings['ffmpeg']) is not str or Path(settings['ffmpeg']).name.lower() != 'ffmpeg.exe'
                or type(settings['sha256']) is not str or not re.fullmatch('[0-9a-f]{64}', settings['sha256'])):
            raise ValueError('Specify the game HWND, local FFmpeg executable and SHA-256')
        self.game, self.hwnd = game, settings['hwnd']
        self.exe = external_path(settings['ffmpeg'], 'FFmpeg executable')
        self.digest = settings['sha256']

    def verify(self):
        if sha(self.exe) != self.digest:
            raise ValueError('The selected FFmpeg binary changed')
        self._check_window()

    def _check_window(self):
        if self.hwnd not in [w['hwnd'] for w in native.focus_owned(self.game).get('ownedWindows', ())]:
            raise ValueError('Game window unavailable or changed')

    def save(self, path):
        self.verify()
        graph = (f'gfxcapture=hwnd={self.hwnd}:capture_cursor=0:capture_border=0:output_fmt=bgra,'
                 'hwdownload,format=bgra,format=rgb24')
        # Keep pixels off disk until the same HWND and game identity have been rechecked.
        result = subprocess.run([str(self.exe), '-nostdin', '-v', 'error', '-filter_complex', graph,
                                 '-frames:v', '1', '-c:v', 'png', '-f', 'image2pipe', 'pipe:1'],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=12)
        self._check_window()
        if result.returncode or not 0 < len(result.stdout) <= capture_artifact.MAX_BYTES:
            raise ValueError('The selected window did not supply a frame with FFmpeg gfxcapture')
        from .storage import atomic_write
        capture_artifact.prepare_output(path, path.parent)
        atomic_write(path, result.stdout)


class ManualCapture:
    """Bind the supplied game once. Paths, provider and process cannot come from speech or MCP."""

    def __init__(self, settings):
        if (type(settings) is not dict or set(settings) not in
                ({'game', 'port'}, {'game', 'port', 'provider'}, {'game', 'port', 'window'})
                or type(settings['port']) is not int or not 0 < settings['port'] < 65536
                or 'provider' in settings and not _named_provider(settings['provider'])):
            raise ValueError('Choose one game, port and either a named renderer or a game window')
        game = settings['game']
        if (type(game) is not dict or set(game) != {'path', 'pid', 'birth'}
                or type(game['path']) is not str or not Path(game['path']).is_absolute()
                or type(game['pid']) is not int or not 0 < game['pid'] < 2**32
                or type(game['birth']) is not int or not 0 < game['birth'] < 2**64):
            raise ValueError('Supply the exact manual game path, PID and creation FILETIME')
        self.game, self.port = dict(game), settings['port']
        exe = Path(game['path']).name.casefold()
        self.edition = next((k for k, v in TARGETS.items() if v['executable'].casefold() == exe), None)
        if not self.edition:
            raise ValueError('Select a running Skyrim SE or VR game')
        self.provider = settings.get('provider')
        self.window = _Window(self.game, settings['window']) if 'window' in settings else None

    def _call(self, tool, body):
        result = local_endpoint.request(self.game, self.port, 'api/tool/' + tool, body)
        if result.get('isError') or result.get('error'):
            raise ValueError('DevBench refused ' + tool)
        return result

    def _guard(self):
        observed = self._call('inspect', {'kind': 'state'})
        require_devbench_release(observed, pid=self.game['pid'], port=self.port, edition=self.edition)
        if not native.alive(self.game):
            raise ValueError('Manual game identity changed')

    def take(self, folder, identifier, say):
        result = capture(external_path(folder, 'capture folder'), identifier, self._guard,
                         lambda body: self._call('capture', body), say, game_root=Path(self.game['path']).parent,
                         provider=self.provider, window=self.window)
        return result
