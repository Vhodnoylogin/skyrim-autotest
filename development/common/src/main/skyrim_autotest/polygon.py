"""Local player dialogue. Each game action needs a separate decision from the paired agent."""
import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import sys
import uuid

from . import owner_text
from .command_bus import strict_json
from .dialogue import Dialogue
from .speech_broker import Broker, DEFAULT_VOICE, VoiceError, audio_path, default_lock


def _parser():
    p = argparse.ArgumentParser(prog='skyrim-autotest polygon', description=__doc__, allow_abbrev=False)
    actions = p.add_subparsers(dest='op', required=True)
    for name, description in (
            ('status', 'Check local speech dependencies without opening devices'),
            ('devices', 'List input and output IDs without recording'),
            ('warmup', 'Load the selected local speech models without audio I/O'),
            ('self-test', 'Synthesize and recognize one new private WAV without audio devices'),
            ('session', 'Describe the exact active player session'),
            ('chat', 'Player console. Press Enter for one utterance only if a microphone is selected'),
            ('submit', 'Submit one typed, WAV or explicitly recorded player turn'),
            ('next', 'Claim one player turn for the configured agent'),
            ('act', 'Order one bounded game action for a claimed turn'),
            ('reply', 'Answer a turn after observation, or clarify without acting'),
            ('receive', 'Deliver one exact reply to the console, a new WAV or a speaker')):
        sub = actions.add_parser(name, help=description, description=description, allow_abbrev=False)
        offline = name in ('status', 'devices', 'warmup', 'self-test')
        if offline or name in ('chat', 'submit', 'receive'):
            sub.add_argument('--broker', type=Path, required=offline, help='Absolute local AudioLab directory')
            sub.add_argument('--python', type=Path, help='Override the AudioLab virtual environment interpreter')
            sub.add_argument('--audio-config', type=Path, help='Override audio.json')
        if not offline:
            sub.add_argument('--run-directory', type=Path, required=True)
        if name in ('chat', 'submit', 'receive'):
            sub.add_argument('--listen-lock', type=Path, help='Same absolute lock as any existing listener')
        if name in ('chat', 'receive', 'self-test'):
            sub.add_argument('--voice', default=DEFAULT_VOICE)
        if name == 'chat':
            sub.add_argument('--input-id')
            sub.add_argument('--output-id')
        if name == 'self-test':
            sub.add_argument('--wav', required=True, type=Path, help='New private WAV')
            sub.add_argument('--text', default='Проверка связи.')
        if name == 'submit':
            sub.add_argument('--id', required=True, help='Stable source event ID for this input')
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument('--text-file', type=Path)
            source.add_argument('--wav', type=Path)
            source.add_argument('--input-id')
            sub.add_argument('--speech-reply', action='store_true', help='Also request a spoken reply')
        if name in ('chat', 'submit'):
            sub.add_argument('--max-ms', type=int, default=10000, choices=range(500, 120001), metavar='500..120000')
        if name in ('next', 'act', 'reply'):
            sub.add_argument('--provider', default='local')
            sub.add_argument('--agent', required=True)
            sub.add_argument('--conversation', required=True)
        if name in ('act', 'reply', 'receive'):
            sub.add_argument('--command-id', required=True)
        if name in ('act', 'reply'):
            sub.add_argument('--claim-id', required=True)
        if name == 'act':
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument('--scene', action='store_true')
            group.add_argument('--request', type=Path, help='Explicit structured game action')
        if name == 'reply':
            sub.add_argument('--text-file', type=Path, required=True)
            sub.add_argument('--clarify', action='store_true', help='Reply without any game action or observation')
        if name == 'receive':
            output = sub.add_mutually_exclusive_group()
            output.add_argument('--output-id')
            output.add_argument('--wav', type=Path)
        if name in ('next', 'act', 'receive', 'chat'):
            sub.add_argument('--wait', type=int, choices=range(301), metavar='0..300',
                             default={'chat': 180, 'act': 30}.get(name, 0))
    return p


def _worker(args):
    live = any(getattr(args, key, None) is not None for key in ('input_id', 'output_id'))
    if not args.broker:
        if live or getattr(args, 'wav', None) or args.audio_config or args.python:
            raise ValueError('Choose --broker with the absolute AudioLab directory')
        return nullcontext()
    lock = (args.listen_lock or default_lock()) if live else None
    return Broker(args.broker, python=args.python, config=args.audio_config, lock=lock)


def _render(args, worker):
    if args.output_id is None and not getattr(args, 'wav', None):
        return None
    wav = audio_path(args.wav, output=True) if getattr(args, 'wav', None) else None
    return lambda text, seconds: worker.render(text, seconds=seconds, voice=args.voice, output_id=args.output_id, wav=wav)


def _chat(session, worker, args):
    from .interactive import request_owner_finish
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError('Chat needs an interactive console. Use submit and receive otherwise')
    render = _render(args, worker)
    input_id = args.input_id
    print('Type a message. /text disables audio. /quit detaches. /finish ends this managed run.', file=sys.stderr)
    if input_id:
        print('Press Enter on an empty line for one microphone turn.', file=sys.stderr)
    while True:
        session.guard()
        print('> ', end='', file=sys.stderr, flush=True)
        line = sys.stdin.readline()
        if not line or line.strip() == '/quit':
            return {'status': 'detached'}
        if line.strip() == '/finish':
            session.guard()
            return request_owner_finish(session.directory)
        if line.strip() == '/text':
            input_id = render = None
            print('Text only for this console.', file=sys.stderr)
            continue
        if not line.strip() and not input_id:
            continue
        try:
            source = dict(text=line.strip()) if line.strip() else dict(input_id=input_id, max_ms=args.max_ms)
            queued = session.submit(uuid.uuid4().hex, worker=worker, speech=bool(render), **source)
        except VoiceError as error:
            if error.code not in ('no_speech', 'incomplete'):
                input_id = render = None
                print('Voice unavailable. Continuing in text only.', file=sys.stderr)
            print(error.code + '. Nothing sent.', file=sys.stderr)
            continue
        key = queued['commandId']
        print('Waiting for the agent, command ' + key, file=sys.stderr, flush=True)
        result = session.receive(key, args.wait)
        if result['status'] != 'displayed':
            return dict(result, commandId=key)
        if render:
            result = session.receive(key, 0, render=render)
            if result['status'] != 'played':
                input_id = render = None
                print('Playback ' + result['status'] + '. No replay. Continuing in text only.', file=sys.stderr)


def run(args):
    if args.op in ('status', 'warmup', 'devices', 'self-test'):
        with _worker(args) as worker:
            if args.op != 'self-test':
                return getattr(worker, args.op)()
            health = worker.status()
            audio = worker.render(args.text, wav=args.wav, voice=args.voice)
            heard = worker.transcribe(args.wav)
            match = args.text.casefold().strip('.!? ') == heard['text'].casefold().strip('.!? ')
            return dict(status='passed' if match else 'mismatch', broker=health, audio=audio, transcript=heard,
                        deviceTested=False)
    agent = (dict(provider=args.provider, agentId=args.agent, conversationId=args.conversation)
             if hasattr(args, 'agent') else None)
    session = Dialogue(args.run_directory, agent=agent)
    if args.op == 'session':
        return session.attached
    if args.op == 'next':
        from .dialogue import wait_for
        return wait_for(session.take, args.wait)
    if args.op == 'act':
        action = (dict(schemaVersion=1, operation='tool', tool='inspect', args={'kind': 'scene'}, timeoutSeconds=5)
                  if args.scene else strict_json(owner_text._read_text(args.request)))
        return session.act(args.command_id, args.claim_id, action, args.wait)
    if args.op == 'reply':
        return session.reply(args.command_id, args.claim_id, owner_text._read_text(args.text_file).strip(), args.clarify)
    with _worker(args) as worker:
        if args.op == 'submit':
            return session.submit(args.id, text=owner_text._read_text(args.text_file) if args.text_file else None,
                                  worker=worker, input_id=args.input_id, max_ms=args.max_ms, wav=args.wav,
                                  speech=args.speech_reply)
        if args.op == 'receive':
            return session.receive(args.command_id, args.wait, render=_render(args, worker))
        return _chat(session, worker, args)


def main(argv):
    parser = _parser()
    if not argv:
        parser.print_help()
        return 0
    args = parser.parse_args(argv)
    try:
        result = run(args)
    except VoiceError as error:
        result = {'status': 'unavailable', 'code': error.code, 'reason': str(error)}
    except KeyboardInterrupt:
        print(json.dumps({'status': 'interrupted', 'gameStopRequested': False}))
        return 130
    print(json.dumps(result, allow_nan=False))
    if result.get('status') == 'waiting':
        return 3
    return 2 if result.get('status') in ('blocked', 'unconfirmed', 'uncertain', 'unavailable', 'mismatch') else 0
