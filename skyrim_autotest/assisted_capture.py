"""One explicit assisted screenshot: spoken countdown, capture, verified file.

Uses a named DevBench renderer and an external PNG destination. Never asks the
game to queue its stock screenshot. The operator verifies the image content.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import time
from urllib.request import Request, urlopen
import zlib

from .voice_inbox import atomic, locked


def image_info(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        offset, compressed, dimensions = 8, bytearray(), None
        ended = False
        while offset + 12 <= len(data):
            size = struct.unpack_from('>I', data, offset)[0]
            kind = data[offset + 4:offset + 8]
            end = offset + 12 + size
            if end > len(data):
                raise ValueError('Truncated PNG chunk')
            payload = data[offset + 8:offset + 8 + size]
            if zlib.crc32(kind + payload) & 0xffffffff != struct.unpack_from('>I', data, end - 4)[0]:
                raise ValueError('PNG CRC mismatch')
            if dimensions is None:
                if kind != b'IHDR' or size != 13:
                    raise ValueError('PNG header missing')
                width, height, depth, colour, compression, filtering, interlace = struct.unpack('>IIBBBBB', payload)
                if depth != 8 or colour not in (0, 2, 4, 6) or compression or filtering or interlace:
                    raise ValueError('Unsupported PNG encoding; do not claim verified image')
                dimensions = width, height
                channels = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
            elif kind == b'IDAT':
                compressed.extend(payload)
            elif kind == b'IEND':
                if size or end != len(data):
                    raise ValueError('Invalid PNG end')
                ended = True
                break
            offset = end
        if not ended or not dimensions or not compressed:
            raise ValueError('Incomplete PNG')
        width, height = dimensions
        expected = height * (1 + width * channels)
        if not width or not height or expected > 128 * 1024 * 1024:
            raise ValueError('Image dimensions exceed bounded decoder')
        decoder = zlib.decompressobj()
        raw = decoder.decompress(compressed, expected + 1)
        if len(raw) != expected or not decoder.eof or decoder.unused_data:
            raise ValueError('Incomplete/excess PNG pixels')
        stride = 1 + width * channels
        if any(raw[i] > 4 for i in range(0, len(raw), stride)):
            raise ValueError('Invalid PNG row filter')
        return dict(format='png', width=width, height=height)
    if data.startswith(b'BM') and len(data) >= 54:
        declared, offset = struct.unpack_from('<I', data, 2)[0], struct.unpack_from('<I', data, 10)[0]
        header, width, height, planes, bits, compression = struct.unpack_from('<IiiHHI', data, 14)
        if header < 40 or width <= 0 or not height or planes != 1 or bits not in (24, 32) or compression != 0:
            raise ValueError('Unsupported BMP encoding')
        expected = abs(height) * (((width * bits + 31) // 32) * 4)
        if declared != len(data) or offset < 14 + header or offset + expected > len(data):
            raise ValueError('Incomplete BMP pixels')
        return dict(format='bmp', width=width, height=abs(height))
    raise ValueError('Unsupported/invalid image; expected PNG or uncompressed BMP')


def speak(text, output):
    env = dict(os.environ, SKYRIM_ASSISTED_TEXT=text, SKYRIM_ASSISTED_OUTPUT=output)
    script = """$ErrorActionPreference='Stop'; $s=New-Object -ComObject SAPI.SpVoice;
$o=@($s.GetAudioOutputs() | Where-Object {$_.GetDescription() -eq $env:SKYRIM_ASSISTED_OUTPUT});
if($o.Count -ne 1){throw 'Exact headset output unavailable or ambiguous'};
$v=@($s.GetVoices() | Where-Object {$_.GetDescription() -match 'Irina'});
if($v.Count -ne 1){throw 'Russian voice unavailable or ambiguous'};
$s.AudioOutput=$o[0]; $s.Voice=$v[0]; $s.Rate=1; [void]$s.Speak($env:SKYRIM_ASSISTED_TEXT,0)"""
    subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                   env=env, check=True, timeout=20, capture_output=True)


def request(port, endpoint, body=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = Request(f'http://127.0.0.1:{port}/api/{endpoint}', data=data,
                  headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=15) as response:
        return json.load(response)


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


def capture(folder, identifier, guard, call, say, *, game_root, provider=None):
    folder, game_root = Path(folder).resolve(), Path(game_root).resolve(strict=True)
    if not game_root.is_dir() or folder.is_relative_to(game_root):
        raise ValueError('Assisted screenshot output must be outside the game directory')
    if provider is not None and not _named_provider(provider):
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
            discovery = call({'kind': 'providers'})
            selected = _select_provider(discovery, provider)
            report.update(providerDiscovery=discovery, selectedProvider=selected)
            say('Сейчас будет скриншот. Три, два, один. Снимаю.')
            report['countdownCompletedAt'] = time.time()
            guard()
            report['status'] = 'capture_requested'
            atomic(report_file, report)
            receipt = call(dict(kind=selected, allowNative=False, excludeUi=False,
                                allowTimeScale=True, checkpointId=identifier,
                                recording='assisted', variant='manual',
                                outDir=str(bundle), resolveRealPath=True, timeoutMs=8000))
            report['providerReceipt'] = receipt
            if (type(receipt) is not dict or receipt.get('ok') is not True
                    or receipt.get('provider') != selected or receipt.get('checkpointId') != identifier
                    or 'sourcePath' in receipt or 'nativeFallback' in receipt.get('degraded', [])):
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
            from .capture_artifact import read as read_artifact
            data = read_artifact(image, bundle)
            info = image_info(data)
            if info['format'] != 'png' or type(receipt.get('bytes')) is not int or receipt['bytes'] != len(data):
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--id', required=True)
    parser.add_argument('--identity', type=Path, required=True, help='External exact game {pid,birth,path}')
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--voice-output', required=True, help='Exact headset SAPI device description')
    parser.add_argument('--provider', help='Named registered renderer, required when more than one is eligible')
    args = parser.parse_args(argv)
    try:
        if os.name != 'nt' or not 1 <= args.port <= 65535:
            raise ValueError('Requires Windows and a verified local DevBench port')
        from . import native
        identity = json.loads(args.identity.read_text(encoding='utf-8-sig'))
        def guard():
            if not native.alive(identity) or request(args.port, 'health').get('pid') != identity['pid']:
                raise ValueError('Original manual game identity unavailable/changed')
        result = capture(args.out, args.id, guard,
                         lambda body: request(args.port, 'tool/capture', body),
                         lambda text: speak(text, args.voice_output),
                         game_root=Path(identity['path']).parent, provider=args.provider)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, zlib.error, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status='unavailable_or_uncertain', reason=str(error)), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
