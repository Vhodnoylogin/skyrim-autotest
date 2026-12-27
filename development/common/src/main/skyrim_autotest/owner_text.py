"""Submit an owner text command or display its exact linked observed reply."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
import time
import uuid

from .command_bus import BusError, CommandBus, external_path, load_config
from .owner_attach import describe, recheck
from .owner_reply_artifact import publish


_NONCE = re.compile(r'[0-9a-f]{32}\Z')
_TEXT_BYTES = 32768


def _read_text(path):
    source = external_path(path.absolute(), 'owner text input file')
    with source.open('rb') as stream:
        data = stream.read(_TEXT_BYTES + 1)
    if len(data) > _TEXT_BYTES:
        raise ValueError('Owner text exceeds the command size limit')
    return data.decode('utf-8')


def _connect(attachment):
    config = load_config(attachment['channelConfig'])
    return CommandBus(config['database'], config['claimTimeoutSeconds'], initialize=False)


def submit(bus, attachment, source_event_id, text, *, kind='text', metadata=None):
    agent = attachment['agentInput']
    session = agent['sessionId']
    source = agent['voiceSourceId' if kind == 'asr.final' else 'textSourceId']
    ack = bus.submit(session, source, source_event_id, kind, text, metadata=metadata,
                     expectedBinding=agent['binding'], expectedChannel=attachment['channelIdentity'])
    item = ack.get('command') if type(ack) is dict else None
    if (type(item) is not dict or ack.get('acknowledged') is not True or type(ack.get('duplicate')) is not bool
            or type(item.get('id')) is not str or not _NONCE.fullmatch(item['id'])
            or item.get('sessionId') != session or item.get('sourceId') != source
            or item.get('sourceEventId') != source_event_id or item.get('binding') != agent['binding']
            or item.get('text') != text or item.get('kind') != kind):
        raise ValueError('The command queue did not acknowledge this exact owner text event')
    return {'status': 'queued', 'runId': attachment['runId'], 'sessionId': session, 'commandId': item['id'],
            'duplicate': ack['duplicate']}


def _escape(character):
    if character == '\\':
        return '\\\\'
    if character.isprintable():
        return character
    code = ord(character)
    return f'\\u{code:04x}' if code <= 0xffff else f'\\U{code:08x}'


def _render(text, command_id):
    lines = ('  ' + ''.join(map(_escape, part)) for part in text.split('\n'))
    return f'Reply {command_id}\n' + '\n'.join(lines) + '\n'


def _digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _terminal_only(stream):
    if not stream.isatty():
        raise ValueError('Owner text receive requires an interactive stderr terminal')


def deliver(bus, attachment, command_id, directory, *, stream, guard, clock=time.time,
            dialogue=False, render=None):
    """One durable delivery, with a separate claim and receipt per requested medium."""
    channel = 'speech' if render else 'response'
    provider = 'speech-broker-v1' if render else 'owner-terminal'
    if not render:
        _terminal_only(stream)
    if type(command_id) is not str or not _NONCE.fullmatch(command_id):
        raise ValueError('Receive needs the exact owner input command ID')
    directory = external_path(directory / 'receipt.json', 'owner terminal receipt').parent
    agent = attachment['agentInput']
    session, binding = agent['sessionId'], agent['binding']
    consumer = provider + '-' + uuid.uuid4().hex
    guard()
    claimed = bus.claim_linked_response(session, command_id, binding, consumer, attachment['channelIdentity'],
                                        channel=channel, dialogue=dialogue)
    item = claimed['item']
    if item is None:
        if claimed.get('receipt'):
            return {'status': 'already-delivered', **claimed['receipt']}
        return {'status': 'blocked', **claimed['blocked']} if claimed['blocked'] else {'status': 'waiting'}

    outbox, claim = item['id'], item['claimId']
    phase = 'reserving-output'
    receipt_path = receipt_ref = None
    try:
        if (not all(type(value) is str and _NONCE.fullmatch(value) for value in (outbox, claim))
                or item['sessionId'] != session or item['binding'] != binding or item['commandId'] != command_id
                or item['channel'] != channel):
            raise ValueError('Player reply claim changed')
        action = None
        if not (dialogue and item['sourceEventId'] == 'dialogue-reply.' + command_id):
            action = item['sourceEventId'].removeprefix('action-reply.')
            linked = bus.action_status(session, command_id, binding)
            if (not _NONCE.fullmatch(action) or item['sourceEventId'] != 'action-reply.' + action
                    or linked['actionId'] != action or linked['state'] != 'completed' or linked['observed'] is not True
                    or not any(r['outboxId'] == outbox and r['channel'] == channel and r['state'] == 'claimed'
                               for r in linked['replies'])):
                raise ValueError('The original observed action or linked terminal claim changed')
        rendered = item['text'] if render else _render(item['text'], command_id)
        started = clock()
        record = {'schemaVersion': 1, 'provider': provider, 'runId': attachment['runId'],
                  'channelIdentity': attachment['channelIdentity'], 'inputSessionId': session, 'binding': binding,
                  'outboxId': outbox, 'actionId': action, 'commandId': command_id, 'consumerId': consumer,
                  'outboxDigest': item['digest'], 'textSha256': _digest(item['text']),
                  'renderedTextSha256': _digest(rendered), 'reservedAt': started}
        directory.mkdir(parents=True, exist_ok=True)
        intent = publish(directory / f'{outbox}.intent.json', record)
        renewal = bus.outbox_renew(session, outbox, claim, consumer)
        cutoff = min(guard(), item['claimUntil'], renewal['claimUntil'])
        if not math.isfinite(cutoff) or cutoff <= clock():
            raise ValueError('The original run or terminal claim expired before output')
        if render:
            phase = 'requesting-speech'
            proof = render(rendered, min(90, cutoff - clock() - .25))
            if type(proof) is not dict or (proof.get('played') is not True
                    and not (isinstance(proof.get('wav'), str) and re.fullmatch('[0-9a-f]{64}', proof.get('sha256', '')))):
                raise ValueError('No playback or file receipt')
            evidence = {'providerReceipt': proof, 'ownerHeard': 'unconfirmed'}
            status = 'played' if proof.get('played') is True else 'synthesized'
            guard()
        else:
            _terminal_only(stream)
            phase = 'writing-terminal'
            if stream.write(rendered) != len(rendered):
                raise ValueError('The terminal did not accept the complete literal response')
            stream.flush()
            status = 'displayed'
            evidence = {'terminal': {'status': 'terminal-write-flushed', 'characterCount': len(rendered)},
                        'ownerRead': 'unconfirmed'}
        phase = 'retaining-terminal-receipt' if not render else 'retaining-speech-receipt'
        completed = clock()
        path = directory / f'{outbox}.receipt.json'
        digest = publish(path, {**record, 'intentSha256': intent, 'completedAt': completed, **evidence})
        receipt_path, receipt_ref = str(path), provider + '-' + digest
        phase = 'committing-outbox'
        if not started <= completed < cutoff:
            raise ValueError('Terminal output completed outside the admitted delivery window')
        bus.outbox_delivered(session, outbox, claim, consumer)
        bus.outbox_complete(session, outbox, claim, consumer, {'outboxId': outbox, 'commandId': command_id,
                                                                'binding': binding, 'receiptRef': receipt_ref})
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as error:
        marked = True
        try:
            bus.outbox_reconcile(session, outbox, 'uncertain', provider + ' requires review at ' + phase,
                                 claimId=claim, consumerId=consumer)
        except (OSError, ValueError, sqlite3.Error):
            marked = False
        return {'status': 'uncertain', 'phase': phase, 'outboxId': outbox, 'uncertaintyRecorded': marked,
                'receipt': receipt_path, 'receiptRef': receipt_ref,
                **({'errorCode': getattr(error, 'code', 'delivery_failed')} if render else {})}
    return {'status': status, 'outboxId': outbox, 'commandId': command_id, 'receipt': receipt_path,
            'receiptRef': receipt_ref, **({'ownerHeard': 'unconfirmed'} if render else {'ownerRead': 'unconfirmed'})}


def _receive(options, attachment, bus):
    def guard():
        return recheck(options.run_directory, attachment)

    end = time.monotonic() + options.wait_seconds
    while True:
        result = deliver(bus, attachment, options.command_id, options.receipt_directory,
                         stream=sys.stderr, guard=guard)
        remaining = end - time.monotonic()
        if result['status'] != 'waiting' or remaining <= 0:
            return result
        time.sleep(min(.25, remaining))


def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest owner-text', description=__doc__)
    modes = parser.add_subparsers(dest='operation', required=True)
    send = modes.add_parser('submit')
    receive = modes.add_parser('receive')
    for mode in (send, receive):
        mode.add_argument('--run-directory', required=True, type=Path)
    send.add_argument('--source-event-id', required=True)
    content = send.add_mutually_exclusive_group(required=True)
    content.add_argument('--text')
    content.add_argument('--text-file', type=Path)
    receive.add_argument('--command-id', required=True)
    receive.add_argument('--receipt-directory', required=True, type=Path)
    receive.add_argument('--wait-seconds', type=int, default=0, choices=range(301), metavar='0..300')
    options = parser.parse_args(argv)
    try:
        if options.operation == 'receive':
            _terminal_only(sys.stderr)
        attachment = describe(options.run_directory)
        bus = _connect(attachment)
        if options.operation == 'submit':
            text = options.text if options.text is not None else _read_text(options.text_file)
            result = submit(bus, attachment, options.source_event_id, text)
        else:
            result = _receive(options, attachment, bus)
    except (OSError, ValueError, sqlite3.Error) as error:
        reason = str(error) if isinstance(error, (BusError, ValueError)) else 'Cannot access the owner text channel'
        result = {'status': 'unavailable', 'reason': reason}
    print(json.dumps(result))
    return 2 if result['status'] in ('blocked', 'uncertain', 'unavailable') else 0
