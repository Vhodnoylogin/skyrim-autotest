"""Private, sequential Speech Broker v1 client. Audio stays in the local worker."""
import json
import os
from pathlib import Path
import subprocess
import threading
import uuid
import wave

from .command_bus import external_path, strict_json
from .storage import sha


MAX_LINE = 65536
DEFAULT_VOICE = 'ru_RU-irina-medium'


class VoiceError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(f'Speech Broker {code}: {detail}')


def _require(condition):
    if not condition:
        raise VoiceError('invalid_response', 'Unexpected voice worker reply')


def _name(value):
    return type(value) is str and 0 < len(value) <= 1024 and value.isprintable() and value == value.strip()


def audio_path(path, *, output=False):
    if Path(path).suffix.lower() != '.wav' or str(path).startswith(('\\\\', '//')):
        raise ValueError('Use a local absolute WAV path outside the repository')
    path = external_path(path, 'private dialogue WAV')
    if output:
        if path.exists() or not path.parent.is_dir():
            raise ValueError('Choose a new WAV output file in an existing directory')
    elif not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Speech Broker expects a WAV file of at most 4 MiB')
    return path


def _check_wav(path):
    try:
        with wave.open(str(path), 'rb') as sound:
            frames = sound.getnframes()
            if (sound.getparams()[:3] != (1, 2, 16000) or not 0 < frames <= 120 * 16000
                    or len(sound.readframes(frames)) != frames * 2):
                raise ValueError('Expected a complete mono PCM16 16 kHz WAV up to 120 s')
    except (wave.Error, EOFError) as error:
        raise ValueError('Unreadable PCM WAV') from error
    return (frames * 1000 + 15999) // 16000


def _check_error(error):
    _require(type(error) is dict and set(error) == {'code', 'message'} and _name(error['code'])
             and type(error['message']) is str)


def _validate(op, args, key, result):
    _require(type(result) is dict)
    if op == 'status':
        _require(all(type(result.get(k)) is bool for k in ('asr', 'tts', 'audio'))
                 and all(type(result.get(k)) is list for k in ('voices', 'languages', 'issues'))
                 and all(_name(s) for s in result['voices'] + result['languages']) and 'model' in result
                 and type(result.get('speakListen', False)) is bool)
    elif op == 'warmup':
        _require(all(type(result.get(k)) is bool for k in ('asr', 'tts'))
                 and type(result.get('elapsedMs')) is int and result['elapsedMs'] >= 0
                 and _name(result.get('model')) and _name(result.get('device')))
    elif op == 'devices':
        for side in ('inputs', 'outputs'):
            entries = result.get(side)
            _require(type(entries) is list and all(type(d) is dict and _name(d.get('id'))
                                                   and _name(d.get('name')) for d in entries))
            _require(len({d['id'] for d in entries}) == len(entries))
    elif op == 'speakListen':
        # Both acknowledgements belong to the same reservation and the same
        # request. Silence after a spoken question is a possible outcome.
        _require(set(result) in ({'playback', 'utterance'}, {'playback', 'listenError'}))
        _validate('speak', args, key, result['playback'])
        if 'utterance' in result:
            _validate('listen', args, key, result['utterance'])
        else:
            _check_error(result['listenError'])
    elif op in ('transcribe', 'listen'):
        segments = result.get('segments')
        _require(result.get('utteranceId') == key and result.get('final') is True and _name(result.get('language'))
                 and type(segments) is list and segments and type(result.get('text')) is str
                 and all(type(result.get(k)) is int for k in ('startMs', 'endMs', 'audioMs'))
                 and 0 < result['audioMs'] <= args.get('maxMs', 120000))
        previous = 0
        for s in segments:
            _require(type(s) is dict and type(s.get('startMs')) is int and type(s.get('endMs')) is int
                     and previous <= s['startMs'] < s['endMs'] <= result['audioMs']
                     and type(s.get('text')) is str and s['text'].strip())
            previous = s['endMs']
        _require(result['startMs'] == segments[0]['startMs'] and result['endMs'] == previous
                 and result['text'] == ' '.join(s['text'] for s in segments))
    else:
        _require(type(result.get('audioMs')) is int and result['audioMs'] > 0
                 and type(result.get('sampleRate')) is int and result['sampleRate'] == 16000)
        if op == 'speak':
            _require(result.get('played') is True and result.get('outputId') == args['outputId'])
        else:
            _require(result.get('wav') == args['wav'] and result['audioMs'] == _check_wav(args['wav']))
    return result


def _speech(text, voice):
    if not _name(voice) or not _name(text) or len(text) > 500:
        raise ValueError('Choose a voice and 1..500 printable characters')
    return dict(voice=voice, text=text)


class Broker:
    """One explicitly chosen interpreter. A lost acknowledgement never triggers a replay."""

    def __init__(self, directory, *, python=None, config=None, lock=None):
        directory = Path(directory)
        python = Path(python or directory / '.venv' / 'Scripts' / 'python.exe')
        config = Path(config or directory / 'audio.json')
        worker = directory / 'voice_worker.py'
        for path in (python, config, worker):
            if not path.is_absolute() or str(path).startswith(('\\\\', '//')) or not path.is_file():
                raise ValueError(f'Expected a local absolute Speech Broker file: {path}')
        self.lock = external_path(lock, 'shared listening lock') if lock else None
        self.command = [str(python), '-I', '-B', '-X', 'utf8', str(worker), '--config', str(config)]
        if self.lock:
            self.command += ['--listen-lock', str(self.lock)]
        self._busy = threading.Lock()
        self.process = None

    def __enter__(self):
        if self.process is not None:
            raise ValueError('Start a new broker after closing a voice session')
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return self

    def __exit__(self, *exc):
        process = self.process
        try:
            process.stdin.close()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait(timeout=5)
        finally:
            process.stdout.close()

    def _request(self, op, args, seconds):
        timeout = min(180000, int(seconds * 1000))
        if timeout < 100:
            raise VoiceError('timeout', 'No time left for audio')
        key = uuid.uuid4().hex
        packet = dict(version=1, id=key, op=op, timeoutMs=timeout, args=args)
        raw = json.dumps(packet, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8') + b'\n'
        if len(raw) > MAX_LINE:
            raise ValueError('Voice request exceeds the v1 line limit')
        p = self.process
        if not p or p.poll() is not None:
            raise VoiceError('unavailable', 'Worker is not running')
        answer = []

        def exchange():
            try:
                p.stdin.write(raw)
                p.stdin.flush()
                answer.append(p.stdout.readline(MAX_LINE + 1))
            except (ValueError, OSError):
                pass

        if not self._busy.acquire(blocking=False):
            raise VoiceError('busy', 'A voice operation is already in progress')
        thread = threading.Thread(target=exchange, daemon=True)
        try:
            thread.start()
            thread.join(timeout / 1000)
            if thread.is_alive():
                raise VoiceError('timeout', 'Worker did not acknowledge in time. Do not repeat playback')
            _require(answer and len(answer[0]) <= MAX_LINE and answer[0].endswith(b'\n'))
            reply = strict_json(answer[0].decode('utf-8'))
            _require(type(reply) is dict and type(reply.get('version')) is int and reply['version'] == 1
                     and reply.get('id') == key and type(reply.get('ok')) is bool)
            if reply['ok']:
                _require('error' not in reply)
                return _validate(op, args, key, reply.get('result'))
            error = reply.get('error')
            _require('result' not in reply)
            _check_error(error)
        except BaseException:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)
            thread.join(timeout=1)
            raise
        finally:
            self._busy.release()
        raise VoiceError(error['code'], error['message'])

    def status(self):
        return self._request('status', {}, 10)

    def warmup(self):
        return self._request('warmup', {}, 120)

    def devices(self):
        return self._request('devices', {}, 10)

    def transcribe(self, wav, seconds=90):
        path = audio_path(wav)
        duration = _check_wav(path)
        result = self._request('transcribe', {'wav': str(path)}, seconds)
        _require(abs(result['audioMs'] - duration) <= 1)
        return result

    def _input(self, input_id, max_ms, seconds):
        if not self.lock or not _name(input_id) or type(max_ms) is not int or not 500 <= max_ms <= 120000:
            raise ValueError('Listening needs an explicit microphone, shared lock and 500..120000 ms bound')
        if seconds * 1000 <= max_ms:
            raise VoiceError('timeout', 'Not enough time left to listen and transcribe')
        return dict(inputId=input_id, maxMs=max_ms)

    def _output(self, output_id):
        if not self.lock or not _name(output_id):
            raise ValueError('Playback requires an explicit output device and a shared lock')
        return dict(outputId=output_id)

    def _live(self, op, args, seconds):
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        return self._request(op, args, seconds)

    def listen(self, input_id, max_ms=10000, seconds=90):
        return self._live('listen', self._input(input_id, max_ms, seconds), seconds)

    def speak_listen(self, text, *, input_id, output_id, voice=DEFAULT_VOICE,
                     max_ms=10000, echo_guard_ms=250, seconds=90):
        call = _speech(text, voice)
        if type(echo_guard_ms) is not int or not 0 <= echo_guard_ms <= 3000:
            raise ValueError('Expected a playback guard from 0 to 3000 ms')
        call.update(self._input(input_id, max_ms, min(seconds, 180) - echo_guard_ms / 1000))
        call.update(self._output(output_id), echoGuardMs=echo_guard_ms)
        return self._live('speakListen', call, seconds)

    def render(self, text, *, voice=DEFAULT_VOICE, output_id=None, wav=None, seconds=90):
        call = _speech(text, voice)
        if (wav is None) == (output_id is None):
            raise ValueError('Choose exactly one output')
        if wav is None:
            return self._live('speak', {**call, **self._output(output_id)}, seconds)
        path = audio_path(wav, output=True)
        result = self._request('synthesize', dict(call, wav=str(path)), seconds)
        return dict(result, sha256=sha(path))


def default_lock():
    base = os.environ.get('LOCALAPPDATA')
    if not base:
        raise ValueError('Set an absolute --listen-lock for live devices')
    return Path(base) / 'Skyrim Autotest' / 'voice' / 'listen.lock'
