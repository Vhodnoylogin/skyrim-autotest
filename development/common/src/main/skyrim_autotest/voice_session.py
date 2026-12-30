"""Host-enabled, half-duplex speech for one agent. Audio and ASR stay in Speech Broker."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
from pathlib import Path
import subprocess
import threading
import time
import zlib

from .command_bus import external_path, strict_json
from .dialogue import require_event
from .speech_broker import Broker, DEFAULT_VOICE, VoiceError
from .storage import atomic_write, locked


MIN_LISTEN_MS, MAX_LISTEN_MS, DEFAULT_LISTEN_MS = 500, 30000, 10000
CAPTURE_SECONDS = 30

# A hint for the agent, never a console command or proof of consent.
_WORDS = {
    'готов': 'ready', 'готова': 'ready', 'я готов': 'ready', 'я готова': 'ready',
    'снять': 'screenshot', 'сделай скриншот': 'screenshot',
    'стоп': 'stop', 'отмена': 'stop', 'не снимай': 'stop', 'не снимать': 'stop',
    'снять не надо': 'stop',
    'не готов': 'wait', 'не готова': 'wait', 'подожди': 'wait',
    'я не готов': 'wait', 'я не готова': 'wait',
}


def intent(utterance):
    if utterance['language'].lower().split('-')[0] == 'ru':
        words = ' '.join(utterance['text'].casefold().split()).rstrip('.!…')
        return _WORDS.get(words, 'speech')
    return 'speech'


def _settings(path):
    path = external_path(path, 'private voice settings')
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('Expected a private voice settings file of at most 64 KiB')
    config = strict_json(path.read_text(encoding='utf-8-sig'))
    required = {'broker', 'inputId', 'outputId', 'listenLock'}
    optional = {'python', 'audioConfig', 'voice', 'echoGuardMs', 'capture'}
    if (type(config) is not dict or not required <= config.keys() <= required | optional
            or any(type(v) is not str or not v.strip() or v != v.strip() or not v.isprintable()
                   for k, v in config.items() if k not in ('echoGuardMs', 'capture'))
            or type(config.get('echoGuardMs', 250)) is not int
            or not 0 <= config.get('echoGuardMs', 250) <= 3000):
        raise ValueError('Choose a local Speech Broker, shared lock and explicit input and output IDs')
    return config


class VoiceSession:
    """Lazy worker. One explicitly requested utterance per turn, independent of game ownership."""

    def __init__(self, settings, work, *, manual=False):
        config = _settings(settings)
        self.folder = external_path(work, 'agent work directory') / 'voice'
        self.capture = None
        if 'capture' in config:
            if not manual:
                raise ValueError('An external game can only be selected in voice-only mode')
            from .manual_capture import ManualCapture
            from .component_selection import require
            self.capture = ManualCapture(config['capture'])
            require(self.capture.edition)
            if self.folder.is_relative_to(Path(self.capture.game['path']).parent.resolve()):
                raise ValueError('Choose an agent work directory outside the game')
        self.broker = Broker(config['broker'], python=config.get('python'),
                             config=config.get('audioConfig'), lock=config['listenLock'])
        self.input = config['inputId']
        self.output = config['outputId']
        self.voice = config.get('voice', DEFAULT_VOICE)
        self.echo = config.get('echoGuardMs', 250)
        self._stack = ExitStack()
        self._busy = threading.Lock()
        self._closed = False
        self._pending = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        with self._busy:
            self._closed = True
            self._pending = None
            self._stack.close()

    @contextmanager
    def _exclusive(self):
        if not self._busy.acquire(blocking=False):
            raise VoiceError('busy', 'A voice turn is already active')
        try:
            if self._closed:
                raise VoiceError('unavailable', 'Voice session closed')
            yield
        finally:
            self._busy.release()

    def _worker(self):
        if self.broker.process is None:
            self._stack.enter_context(self.broker)
        return self.broker

    def _status(self):
        worker = self._worker()
        status, devices = worker.status(), worker.devices()
        return dict(inputReady=status['audio'] and status['asr'] and
                    any(d['id'] == self.input for d in devices['inputs']),
                    outputReady=status['audio'] and status['tts'] and self.voice in status['voices'] and
                    any(d['id'] == self.output for d in devices['outputs']),
                    speakListen=status.get('speakListen', False), captureConfigured=bool(self.capture))

    def voice_status(self, *, warmup=False):
        """Inventory or preload models without recording, playback or game access."""
        if type(warmup) is not bool:
            raise ValueError('warmup must be a boolean')
        with self._exclusive():
            info = self._status()
            if warmup:
                info['warmup'] = self.broker.warmup()
            return info

    @contextmanager
    def _turn(self, operation, event):
        require_event(event)
        with self._exclusive(), locked(external_path(self.folder, 'voice folder')):
            # Reserve before any side effect. A lost acknowledgement must not
            # repeat audio after reconnecting or reopening the same workspace.
            marker = self.folder / (sha256(event.encode('ascii')).hexdigest() + '.turn')
            try:
                atomic_write(marker, operation)
            except FileExistsError as exc:
                raise VoiceError('duplicate', 'Voice event already reserved. Do not replay it') from exc
            self._pending = None
            atomic_write(self.folder / 'last', marker.name, replace=True)
            yield marker.name

    def _play(self, text):
        return self._worker().render(text, voice=self.voice, output_id=self.output)

    def speak(self, event, text):
        with self._turn('speak', event):
            if not self._status()['outputReady']:
                raise VoiceError('unavailable', 'Selected speech output or voice unavailable')
            return dict(event=event, playback=self._play(text))

    def listen(self, event, *, prompt=None, maxMs=DEFAULT_LISTEN_MS):
        if type(maxMs) is not int or not MIN_LISTEN_MS <= maxMs <= MAX_LISTEN_MS:
            raise ValueError('maxMs must be an integer from 500 to 30000')
        with self._turn('listen', event) as marker:
            status = self._status()
            if not status['inputReady']:
                raise VoiceError('unavailable', 'Selected microphone or speech recognition unavailable')
            if prompt is None:
                answer = dict(utterance=self.broker.listen(self.input, maxMs))
            else:
                if not status['outputReady'] or not status['speakListen']:
                    raise VoiceError('unavailable', 'Prompted listening needs speakListen and the selected output')
                answer = self.broker.speak_listen(prompt, input_id=self.input, output_id=self.output,
                                                 voice=self.voice, max_ms=maxMs, echo_guard_ms=self.echo)
            if 'listenError' in answer:
                return dict(event=event, heard=False, intent=None, **answer)
            utterance = answer['utterance']
            hint = intent(utterance)
            if hint == 'screenshot' and self.capture:
                self._pending = (utterance['utteranceId'], time.monotonic() + CAPTURE_SECONDS, marker)
            return dict(event=event, heard=True, intent=hint, capturePending=bool(self._pending), **answer)

    def voice_capture(self, utteranceId):
        """Consume only the latest, unexpired screenshot request, exactly once."""
        with self._exclusive(), locked(external_path(self.folder, 'voice folder')):
            if (not self._pending or self._pending[0] != utteranceId or self._pending[1] <= time.monotonic()
                    or (self.folder / 'last').read_text(encoding='ascii') != self._pending[2]):
                raise VoiceError('no_request', 'No current screenshot request with this utterance ID')
            _, deadline, marker = self._pending
            self._pending = None
            atomic_write(self.folder / 'last', 'consumed', replace=True)
            if not self._status()['outputReady']:
                raise VoiceError('unavailable', 'The player cannot be warned on the selected output')
            notices = []

            def warn(text):
                if time.monotonic() >= deadline:
                    raise VoiceError('no_request', 'Screenshot request expired before the countdown')
                notices.append(self._play(text))
                if time.monotonic() >= deadline:
                    raise VoiceError('no_request', 'Screenshot request expired during the countdown')

            try:
                shot = self.capture.take(self.folder / 'screenshots', marker[:-5], warn)
            except (RuntimeError, zlib.error) as exc:
                raise ValueError('Unable to verify the requested screenshot') from exc
            result = {key: shot[key] for key in ('image', 'imageInfo', 'sha256', 'bytes', 'captureFileVerified',
                                                  'visualContentVerified')}
            result.update(utteranceId=utteranceId, warning=notices[0])
            try:
                result['playback'] = self._play('Снимок сохранён. Можно двигаться.')
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                result['completionError'] = getattr(error, 'code', 'unavailable')
            return result
