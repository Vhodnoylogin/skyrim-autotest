"""Deliver one observed owner-action speech reply through an explicit Windows output."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time
import uuid

from .command_bus import BusError, CommandBus, binding_value, external_path, load_config, strict_json


_SPEECH_LIMIT = 20
_NONCE = re.compile(r'[0-9a-f]{32}\Z')
_SAPI_SETUP = """
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$sapi = New-Object -ComObject SAPI.SpVoice
$outputs = $sapi.GetAudioOutputs()
$voices = $sapi.GetVoices()
"""
_SAPI_LIST = _SAPI_SETUP + """
$outputTokens = @(for ($i = 0; $i -lt $outputs.Count; $i++) {
    $token = $outputs.Item($i)
    @{id = [string]$token.Id; description = [string]$token.GetDescription()}
})
$voiceTokens = @(for ($i = 0; $i -lt $voices.Count; $i++) {
    $token = $voices.Item($i)
    @{id = [string]$token.Id; description = [string]$token.GetDescription()}
})
@{outputs = $outputTokens; voices = $voiceTokens} | ConvertTo-Json -Compress -Depth 4
"""
_SAPI_SPEAK = _SAPI_SETUP + """
$request = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$matchingOutput = @(for ($i = 0; $i -lt $outputs.Count; $i++) {
    if ([string]$outputs.Item($i).Id -ceq $request.outputToken) { $outputs.Item($i) }
})
$matchingVoice = @(for ($i = 0; $i -lt $voices.Count; $i++) {
    if ([string]$voices.Item($i).Id -ceq $request.voiceToken) { $voices.Item($i) }
})
if ($matchingOutput.Count -ne 1 -or $matchingVoice.Count -ne 1) {
    throw 'Exact SAPI output or voice is unavailable'
}
$sapi.Voice = $matchingVoice[0]
$sapi.AudioOutput = $matchingOutput[0]
if ($sapi.AudioOutput.Id -cne $request.outputToken -or $sapi.Voice.Id -cne $request.voiceToken) {
    throw 'Selected SAPI tokens differ from the request'
}
$sapi.SynchronousSpeakTimeout = [int]$request.timeoutMs
# SVSFIsNotXML requests synchronous literal text, without SSML or file interpretation.
$stream = $sapi.Speak([string]$request.text, 16)
$done = $sapi.WaitUntilDone(0)
$status = $sapi.Status
@{outputToken = [string]$sapi.AudioOutput.Id; voiceToken = [string]$sapi.Voice.Id;
  streamNumber = [int]$stream; lastStreamNumberQueued = [int]$status.LastStreamNumberQueued;
  runningState = [int]$status.RunningState; lastHResult = [int]$status.LastHResult;
  waitUntilDone = [bool]$done} | ConvertTo-Json -Compress
"""


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
            + '\n').encode('utf-8')


def _run_sapi(script, payload, timeout):
    if os.name != 'nt':
        raise ValueError('Windows SAPI is unavailable on this host')
    executable = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    child = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-Command', script],
                           input=_json_bytes(payload), capture_output=True, timeout=timeout,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    if child.returncode != 0 or not 0 < len(child.stdout) <= 65536:
        raise ValueError('SAPI did not return a bounded result')
    return strict_json(child.stdout.decode('utf-8-sig'))


def speak_windows(text, output_token, voice_token, timeout):
    return _run_sapi(_SAPI_SPEAK, {'text': text, 'outputToken': output_token, 'voiceToken': voice_token,
                                 'timeoutMs': max(1, int(timeout * 1000))}, timeout)


def _token(value):
    if (type(value) is not str or not 1 <= len(value) <= 1024
            or value != value.strip() or not value.isprintable()):
        raise ValueError('An exact SAPI object token ID is required')
    return value


def devices():
    result = _run_sapi(_SAPI_LIST, {}, 10)
    if (type(result) is not dict or set(result) != {'outputs', 'voices'}
            or any(type(rows) is not list or len(rows) > 256
                   or any(type(row) is not dict or set(row) != {'id', 'description'}
                          or not _token(row['id']) or type(row['description']) is not str for row in rows)
                   for rows in result.values())):
        raise ValueError('Invalid SAPI device enumeration')
    return result


def _publish(path, value):
    """Publish one complete file without replacing an earlier intent or receipt."""
    path = external_path(path, 'owner speech artifact')
    data = _json_bytes(value)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return hashlib.sha256(data).hexdigest()


def _finished(proof, output_token, voice_token):
    return (type(proof) is dict
            and set(proof) == {'outputToken', 'voiceToken', 'streamNumber', 'lastStreamNumberQueued',
                               'runningState', 'lastHResult', 'waitUntilDone'}
            and proof['outputToken'] == output_token and proof['voiceToken'] == voice_token
            and all(type(proof[key]) is int for key in ('streamNumber', 'lastStreamNumberQueued',
                                                       'runningState', 'lastHResult'))
            and 0 < proof['streamNumber'] <= 2**31 - 1 and proof['lastStreamNumberQueued'] == proof['streamNumber']
            and proof['runningState'] == 1 and proof['lastHResult'] == 0 and proof['waitUntilDone'] is True)


def deliver(bus, session_id, binding, directory, output_token, voice_token, *, speak=None, clock=time.time):
    """Attempt one linked outbox head. This witness concerns the provider, not human hearing."""
    binding = binding_value(binding)
    _token(output_token)
    _token(voice_token)
    directory = external_path(directory, 'owner speech receipts')
    # Validate the directory itself against Git ancestry even before the first receipt exists.
    external_path(directory / 'receipt.json', 'owner speech receipt')
    directory.mkdir(parents=True, exist_ok=True)
    consumer = 'owner-speech-' + uuid.uuid4().hex
    claimed = bus.outbox_next(session_id, 'speech', consumer, linkedBinding=binding)
    item = claimed['item']
    if item is None:
        return {'status': 'blocked', **claimed['blocked']} if claimed['blocked'] else {'status': 'waiting'}
    outbox = item['id']
    claim = item['claimId']
    phase = 'reserving-output'
    receipt_path = None
    reference = None
    try:
        action = item['sourceEventId'].removeprefix('action-reply.')
        if not all(type(value) is str and _NONCE.fullmatch(value) for value in (outbox, claim, action, item['commandId'])):
            raise ValueError('Invalid linked speech identity')
        action_status = bus.action_status(session_id, item['commandId'], binding)
        if (item['binding'] != binding or item['sessionId'] != session_id or item['channel'] != 'speech'
                or action_status['actionId'] != action or action_status['state'] != 'completed'
                or action_status['observed'] is not True
                or not any(reply['outboxId'] == outbox and reply['channel'] == 'speech' and reply['state'] == 'claimed'
                           for reply in action_status['replies'])):
            raise ValueError('Original observed action or owned speech claim changed')
        started = clock()
        available = item['claimUntil'] - started
        if not math.isfinite(available) or available <= .25:
            raise ValueError('Speech claim has insufficient time for a bounded provider request')
        record = {'schemaVersion': 1, 'provider': 'windows-sapi', 'inputSessionId': session_id,
                  'binding': binding, 'channelIdentity': bus.identity(), 'outboxId': outbox,
                  'commandId': item['commandId'], 'actionId': action, 'consumerId': consumer,
                  'outboxDigest': item['digest'], 'textSha256': hashlib.sha256(item['text'].encode('utf-8')).hexdigest(),
                  'outputToken': output_token, 'voiceToken': voice_token, 'reservedAt': started}
        reservation = _publish(directory / f'{outbox}.intent.json', record)
        # Verify the same pending claim again immediately before the only playback attempt.
        renewed = bus.outbox_renew(session_id, outbox, claim, consumer)
        claim_end = min(item['claimUntil'], renewed['claimUntil'])
        remaining = claim_end - clock() - .25
        if not math.isfinite(remaining) or remaining <= 0:
            raise ValueError('Speech claim expired before playback')
        phase = 'provider-playback'
        proof = (speak if speak is not None else speak_windows)(item['text'], output_token, voice_token,
                                                               min(_SPEECH_LIMIT, remaining))
        if not _finished(proof, output_token, voice_token):
            raise ValueError('The exact SAPI playback stream was not observed complete')
        phase = 'retaining-provider-receipt'
        path = directory / f'{outbox}.receipt.json'
        completed = clock()
        receipt_hash = _publish(path, {**record, 'intentSha256': reservation, 'completedAt': completed,
                                       'providerReceipt': proof, 'ownerHeard': 'unconfirmed'})
        receipt_path = str(path)
        reference = 'owner-speech-' + receipt_hash
        phase = 'committing-outbox'
        if not started <= completed < claim_end:
            raise ValueError('The provider returned outside the original outbox claim')
        bus.outbox_delivered(session_id, outbox, claim, consumer)
        bus.outbox_complete(session_id, outbox, claim, consumer,
                            {'outboxId': outbox, 'commandId': item['commandId'], 'binding': binding,
                             'receiptRef': reference})
    except (BusError, OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError):
        marked = True
        try:
            bus.outbox_reconcile(session_id, outbox, 'uncertain', 'Owner speech requires review at ' + phase,
                                 claimId=claim, consumerId=consumer)
        except (BusError, OSError, sqlite3.Error):
            marked = False
        return {'status': 'uncertain', 'outboxId': outbox, 'phase': phase, 'uncertaintyRecorded': marked,
                'receipt': receipt_path, 'receiptRef': reference}
    return {'status': 'played', 'outboxId': outbox, 'receipt': receipt_path,
            'receiptRef': reference, 'ownerHeard': 'unconfirmed'}


def main(argv=None, *, channel_config=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest owner-speech')
    commands = parser.add_subparsers(dest='operation', required=True)
    commands.add_parser('devices', help='List exact Windows SAPI output/voice token IDs without playing audio')
    playback = commands.add_parser('deliver', help='Deliver one completed linked speech reply from an owned session')
    playback.add_argument('--session-id')
    playback.add_argument('--binding', type=Path, help='UTF-8 JSON with the exact agent binding')
    playback.add_argument('--run-directory', type=Path, help='Use the exact active paired run')
    playback.add_argument('--receipt-directory', type=Path, required=True)
    playback.add_argument('--output-token', required=True)
    playback.add_argument('--voice-token', required=True)
    playback.add_argument('--wait-seconds', type=int, default=0, choices=range(301), metavar='0..300')
    options = parser.parse_args(argv)
    try:
        if options.operation == 'devices':
            value = devices()
        else:
            if os.name != 'nt':
                raise ValueError('Speech delivery requires Windows SAPI')
            explicit = (channel_config, options.session_id, options.binding)
            if options.run_directory:
                if any(value is not None for value in explicit):
                    raise ValueError('Use --run-directory without --config, --session-id or --binding')
                from .owner_attach import describe

                attached = describe(options.run_directory)
                channel_config = attached['channelConfig']
                session_id = attached['agentInput']['sessionId']
                binding = attached['agentInput']['binding']

                def guard():
                    current = describe(options.run_directory)
                    if any(current[key] != attached[key] for key in
                           ('runId', 'channelConfig', 'channelIdentity', 'agentInput')):
                        raise ValueError('The original attached owner speech route changed')
                    return min(attached['expiresAtUnixSeconds'], current['expiresAtUnixSeconds'])

                def play(text, output, voice, timeout):
                    limit = guard() - time.time()
                    if limit <= .25:
                        raise ValueError('The original attached owner speech route is expiring')
                    return speak_windows(text, output, voice, min(timeout, limit - .25))
            else:
                if any(value is None for value in explicit):
                    raise ValueError('Use --config, --session-id and --binding or the exact --run-directory')
                session_id = options.session_id
                binding = strict_json(external_path(options.binding, 'agent binding').read_text(encoding='utf-8-sig'))
                play = guard = None
            args = load_config(channel_config)
            bus = CommandBus(args['database'], args['claimTimeoutSeconds'])
            end = time.monotonic() + options.wait_seconds
            while True:
                if guard is not None:
                    guard()
                    if bus.identity() != attached['channelIdentity']:
                        raise ValueError('The speech database differs from the attached command channel')
                value = deliver(bus, session_id, binding, options.receipt_directory,
                                options.output_token, options.voice_token, speak=play)
                remaining = end - time.monotonic()
                if value['status'] != 'waiting' or remaining <= 0:
                    break
                time.sleep(min(.25, remaining))
        print(json.dumps(value, ensure_ascii=True))
        return 2 if value.get('status') in ('blocked', 'uncertain') else 0
    except (BusError, ValueError, OSError, KeyError, UnicodeError, sqlite3.Error, subprocess.SubprocessError) as error:
        reason = str(error) if isinstance(error, (BusError, ValueError)) else 'Cannot access the owner speech provider or channel'
        print(json.dumps({'status': 'unavailable', 'reason': reason}, ensure_ascii=True))
        return 2
