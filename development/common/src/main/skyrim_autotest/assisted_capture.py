"""One explicit assisted screenshot: spoken countdown, capture, verified file.

Uses a named DevBench renderer and an external PNG destination. Never asks the
game to queue its stock screenshot. The operator verifies the image content.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import zlib

from .capture_artifact import image_info
from .manual_capture import ManualCapture, capture
from .command_bus import strict_json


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
        config = dict(game=strict_json(args.identity.read_text(encoding='utf-8-sig')), port=args.port)
        if args.provider is not None:
            config['provider'] = args.provider
        source = ManualCapture(config)
        result = source.take(args.out, args.id, lambda text: speak(text, args.voice_output))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, zlib.error, subprocess.SubprocessError) as error:
        print(json.dumps(dict(status='unavailable_or_uncertain', reason=str(error)), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
