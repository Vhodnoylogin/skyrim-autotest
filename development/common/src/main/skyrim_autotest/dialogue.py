"""One player, one live agent binding, two channels. Human language never goes to the game."""
import hashlib
from pathlib import Path
import sys
import time

from . import owner_attach, owner_text
from .command_bus import binding_value, external_path
from .owner_reply_artifact import publish
from .speech_broker import audio_path
from .storage import sha


def require_event(event):
    if (not isinstance(event, str) or not event.isascii() or not 1 <= len(event) <= 96
            or not all(c.isalnum() or c in '._:-' for c in event)):
        raise ValueError('Use a stable event ID of 1..96 ASCII letters, digits or ._:-')


def scene_name_hints(scene):
    """Display candidates only. Preserve exact labels, IDs and the observation digest."""
    hints = {}
    for key in ('cell', 'location', 'worldspace'):
        entry = scene.get(key)
        name = entry.get('name') if isinstance(entry, dict) else None
        if not isinstance(name, str) or not ('Р' in name or 'С' in name):
            continue
        try:
            # Windows maps the undefined CP1251 byte 98 to U+0098 in some Skyrim strings.
            raw = b'\x98'.join(s.encode('cp1251') for s in name.split('\x98'))
            candidate = raw.decode('utf-8')
        except UnicodeError:
            continue
        if candidate.isprintable() and sum('А' <= c <= 'я' or c in 'Ёё' for c in candidate) >= 2:
            hints[key] = {'candidate': candidate, 'basis': 'utf8-bytes-read-as-windows-1251'}
    return hints


def wait_for(poll, seconds):
    end = time.monotonic() + seconds
    while True:
        value = poll()
        left = end - time.monotonic()
        if value['status'] != 'waiting' or left <= 0:
            return value
        time.sleep(min(.25, left))


class Dialogue:
    def __init__(self, directory, *, agent=None):
        self.directory = Path(directory)
        self.attached = owner_attach.describe(self.directory)
        self.route = self.attached['agentInput']
        self.session = self.route['sessionId']
        self.binding = self.route['binding']
        self.channel = self.attached['channelIdentity']
        if agent is not None and binding_value(agent) != self.binding:
            raise ValueError('This session belongs to another conversation or agent')
        self.bus = owner_text._connect(self.attached)
        self.receipts = Path(self.attached['channelConfig']).parent / 'player-receipts'

    def guard(self):
        until = owner_attach.recheck(self.directory, self.attached)
        if self.bus.identity() != self.channel or until <= time.time():
            raise ValueError('The original player channel is no longer active')
        return until

    def submit(self, event, *, text=None, worker=None, wav=None, input_id=None, max_ms=10000, speech=False):
        require_event(event)
        if sum(v is not None for v in (text, wav, input_id)) != 1:
            raise ValueError('Choose exactly one input for each turn')
        key = self.attached['runId'] + '.' + event
        kind = 'text'
        meta = {'speechReply': speech}
        if text is None:
            kind = 'asr.final'
            if wav is not None:
                path = audio_path(wav)
                before = sha(path)
                heard = worker.transcribe(path, min(120, self.guard() - time.time() - .25))
                if sha(path) != before:
                    raise ValueError('Input audio changed during recognition')
                meta.update(source='wav', wavSha256=before)
            else:
                # One explicit request, even if the adapter loses its reply or restarts.
                self.guard()
                marker = self.receipts / ('listen-' + hashlib.sha256(key.encode()).hexdigest() + '.json')
                external_path(marker, 'listening receipt').parent.mkdir(parents=True, exist_ok=True)
                publish(marker, {'runId': self.attached['runId'], 'event': event, 'at': time.time()})
                heard = worker.listen(input_id, max_ms, min(180, self.guard() - time.time() - .25))
                meta.update(source='microphone', utteranceId=heard['utteranceId'])
            text = heard['text']
            meta.update(provider='speech-broker-v1', language=heard['language'], startMs=heard['startMs'],
                        endMs=heard['endMs'], audioMs=heard['audioMs'])
        self.guard()
        return owner_text.submit(self.bus, self.attached, key, text, kind=kind, metadata=meta)

    def take(self):
        self.guard()
        result = self.bus.next(self.session, self.binding)
        row = result['command']
        if not row:
            return {'status': 'blocked', **result['blocked']} if result['blocked'] else {'status': 'waiting'}
        expected = {'text': self.route['textSourceId'], 'asr.final': self.route['voiceSourceId']}
        if row['sourceId'] != expected.get(row['kind']) or row['binding'] != self.binding:
            raise ValueError('Unrecognized player input or target')
        self.guard()
        self.bus.delivered(self.session, row['id'], row['claimId'], self.binding)
        return dict(status='delivered', commandId=row['id'], claimId=row['claimId'], claimUntil=row['claimUntil'],
                    text=row['text'], kind=row['kind'], metadata=row['metadata'], actions=self.route['actions'])

    def act(self, command_id, claim_id, request, seconds):
        self.guard()
        linked = self.bus.route_action(self.session, command_id, claim_id, self.binding, request)

        def poll():
            self.guard()
            result = self.bus.action_status(self.session, command_id, self.binding)
            if result['actionId'] != linked['actionId']:
                raise ValueError('The linked game action changed')
            state = result['state']
            status = 'waiting' if state in ('received', 'claimed', 'delivered') else (
                'observed' if state == 'completed' and result['observed'] else 'unconfirmed')
            receipt = dict(result, status=status, duplicate=linked['duplicate'])
            observed = result.get('result')
            if (status == 'observed' and isinstance(observed, dict) and observed.get('outcome') == 'scene-observed'
                    and isinstance(observed.get('scene'), dict) and (hints := scene_name_hints(observed['scene']))):
                receipt['sceneNameHints'] = hints
            return receipt

        return wait_for(poll, seconds)

    def reply(self, command_id, claim_id, text, dialogue_only):
        self.guard()
        return self.bus.reply_turn(self.session, command_id, claim_id, self.binding, self.channel, text,
                                   dialogue_only=dialogue_only)

    def receive(self, command_id, seconds, *, render=None, stream=None):
        def poll():
            return owner_text.deliver(self.bus, self.attached, command_id, self.receipts, guard=self.guard,
                                      stream=stream if stream is not None else sys.stderr,
                                      dialogue=True, render=render)

        return wait_for(poll, seconds)
