"""Correlate a bounded native hit capture with one owned SE attack pulse."""
import re
import time
import uuid

from .session_guard import Blocked
from . import native
from .actor_domain import form
from .fixture_actors import owned_world as _world
from .inspect_extension import _module
from .platform import Backend
from .restart_budget import digest


CONTRACT = 'devbench-engine-hit/1'
TOOL = 'engine_hits'
PLAYER = '0x00000014'
MAX_WINDOW_MS = 5000
CAPACITY = 32
FLAGS = {'powerAttack': 1, 'sneakAttack': 2, 'bashAttack': 4, 'blocked': 8}
_FORM = re.compile(r'0x[0-9A-F]{8}\Z')
_SHA256 = re.compile(r'[a-f0-9]{64}\Z')


def policy(value):
    if (type(value) is not dict or set(value) != {'devbenchSha256'}
            or type(value['devbenchSha256']) is not str or not _SHA256.fullmatch(value['devbenchSha256'])):
        raise ValueError('engine_hit_witness requires the exact DevBench candidate DLL SHA-256')
    return value


def planned(scenario, configuration):
    required = False
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section) or ():
            if step.get('tool') != 'platform':
                continue
            args = step.get('args', {})
            request = args.get('request', {})
            if request.get('domain') != 'se-gameplay' or request.get('action') != 'attack' or request.get('requireEngineHit') is not True:
                continue
            if args.get('operation') != 'input.perform' or section != 'steps' or scenario.get('kind') in ('vr-hand-probe', 'vr-mobility-probe'):
                raise ValueError('Engine hit confirmation requires a standard SE attack step')
            required = True
    if required:
        if configuration.get('game_edition', 'vr') != 'se':
            raise ValueError('Engine hit confirmation is an SE attack candidate')
        policy(configuration.get('engine_hit_witness'))
    return required


def _integer(value, minimum=1, maximum=2**63 - 1):
    return type(value) is int and minimum <= value <= maximum


def _envelope(reply, world, action):
    game = world['game']
    if (type(reply) is not dict or reply.get('contract') != CONTRACT or reply.get('action') != action
            or not _integer(reply.get('pid'), maximum=2**32 - 1) or reply['pid'] != game['pid']
            or not _integer(reply.get('processCreatedFileTime100ns'))
            or reply['processCreatedFileTime100ns'] != game['birth']
            or not _integer(reply.get('worldEpoch'), 0)):
        raise ValueError(f'Invalid or foreign native engine hit {action} receipt')
    return reply['worldEpoch']


def _image(backend, world):
    pin = policy(backend.s.state['configuration'].get('engine_hit_witness'))
    return _module(backend, world['game'], {'basename': 'devbench.dll', 'sha256': pin['devbenchSha256']})


def _registry(backend, world):
    from .runner import request
    registry = request(world['port'], 'api/tools', timeout=min(3, backend.remaining()))
    return registry_schema_digest(registry)


def registry_schema_digest(registry):
    tools = registry.get('tools') if type(registry) is dict else None
    rows = [row for row in tools if type(row) is dict and row.get('name') == TOOL] if type(tools) is list else []
    schema = rows[0].get('inputSchema') if len(rows) == 1 and rows[0].get('readOnly') is not True else None
    fields = schema.get('properties') if type(schema) is dict else None
    expected = {'action': 'string', 'captureId': 'string', 'targetRef': 'string', 'maximumMs': 'integer'}
    if (type(fields) is not dict or schema.get('type') != 'object'
            or any(type(fields.get(key)) is not dict or fields[key].get('type') != kind
                   for key, kind in expected.items())):
        raise ValueError('Native engine hit registry lacks the published capture schema')
    actions, window = fields['action'].get('enum'), fields['maximumMs']
    if (type(actions) is not list or any(type(action) is not str for action in actions)
            or sorted(actions) != ['arm', 'capabilities', 'finish']
            or type(window.get('minimum')) is not int or window['minimum'] != 100
            or type(window.get('maximum')) is not int or window['maximum'] != MAX_WINDOW_MS):
        raise ValueError('Native engine hit registry has incompatible actions or lease bounds')
    return digest(schema)


def _admit(backend, world):
    image = _image(backend, world)
    schema_hash = _registry(backend, world)
    capabilities = backend.call(TOOL, {'action': 'capabilities'})
    native_epoch = _envelope(capabilities, world, 'capabilities')
    if (capabilities.get('installed') is not True or capabilities.get('loading') is not False
            or type(capabilities.get('maxWindowMs')) is not int or capabilities['maxWindowMs'] != MAX_WINDOW_MS
            or type(capabilities.get('capacity')) is not int or capabilities['capacity'] != CAPACITY
            or _world(backend) != world):
        raise ValueError('Owned native engine hit collection unavailable')
    result = {'world': world, 'worldEpoch': native_epoch, 'module': image, 'inputSchemaSha256': schema_hash}
    session = backend.s
    session.state['engineHitCapability'] = result
    session.save()
    session.log('engine-hit-capability', **result)
    return result


def qualify_scenario(session, scenario):
    if not planned(scenario, session.state['configuration']):
        return
    session.phase('qualify-engine-hit-witness', 15)
    backend = Backend(session, time.monotonic() + 12)
    try:
        _admit(backend, _world(backend))
    except Exception as error:
        session.log('engine-hit-capability-refused', reason=str(error))
        raise Blocked(f'Engine hit provider unavailable: {error}') from error


def _same_target(binding, expected_form, expected_handle):
    return (type(binding) is dict and binding.get('form') == expected_form
            and _integer(binding.get('handle'), maximum=2**32 - 1) and binding['handle'] == expected_handle)


def _validate_arm(reply, world, admitted, capture, player_handle, target, target_handle, maximum_ms, *, frequency=None):
    epoch = _envelope(reply, world, 'arm')
    if frequency is None:
        frequency = native.qpc_frequency()
    if (epoch != admitted['worldEpoch'] or reply.get('captureId') != capture
            or not _same_target(reply.get('player'), PLAYER, player_handle)
            or not _same_target(reply.get('target'), target, target_handle)
            or not _integer(reply.get('qpcFrequency')) or reply['qpcFrequency'] != frequency
            or not _integer(reply.get('armedQpc')) or not _integer(reply.get('deadlineQpc'))
            or not 0 < reply['deadlineQpc'] - reply['armedQpc'] <= maximum_ms * frequency // 1000 + 1):
        raise ValueError('Native engine hit capture differs from the exact armed actor incarnations or clock')


def _validate_close(reply, arm, world, pulse_start, finished_at):
    epoch = _envelope(reply, world, 'finish')
    for key in ('captureId', 'player', 'target', 'armedQpc', 'deadlineQpc', 'qpcFrequency'):
        if reply.get(key) != arm[key]:
            raise ValueError('Native engine hit receipt does not match its arm')
    closed, rows = reply.get('closedQpc'), reply.get('records')
    if (epoch != arm['worldEpoch'] or reply.get('expired') is not False
            or type(reply.get('lossCount')) is not int or reply['lossCount'] != 0
            or not _integer(closed) or not _integer(pulse_start) or not _integer(finished_at)
            or not _same_target(reply.get('player'), PLAYER, arm['player']['handle'])
            or not _same_target(reply.get('target'), arm['target']['form'], arm['target']['handle'])
            or not all(_integer(reply.get(key)) for key in ('armedQpc', 'deadlineQpc', 'qpcFrequency'))
            or not arm['armedQpc'] <= pulse_start <= closed <= min(arm['deadlineQpc'], finished_at)
            or type(rows) is not list or len(rows) > CAPACITY):
        raise ValueError('Native engine hit capture is expired, lossy or outside the owned input window')
    last_sequence, last_tick = 0, arm['armedQpc']
    for event in rows:
        if (type(event) is not dict or not _integer(event.get('sequence')) or event['sequence'] != last_sequence + 1
                or not _integer(event.get('qpcTicks')) or not last_tick <= event['qpcTicks'] <= closed
                or event.get('causeForm') != PLAYER or event.get('targetForm') != arm['target']['form']
                or not all(type(event.get(key)) is str and _FORM.fullmatch(event[key])
                           for key in ('sourceForm', 'projectileForm'))
                or not _integer(event.get('flags'), 0, 255)):
            raise ValueError('Native engine hit record has invalid identity, flags or ordering')
        last_sequence, last_tick = event['sequence'], event['qpcTicks']
    return rows


def _matched_event(reply, arm, world, pulse_start, finished_at, weapon):
    rows = _validate_close(reply, arm, world, pulse_start, finished_at)
    candidates = [event for event in rows if pulse_start <= event['qpcTicks'] and event['sourceForm'] == weapon]
    if len(candidates) != 1:
        raise ValueError('No unique matching player hit in the captured input interval')
    event = candidates[0]
    return {**event, **{name: bool(event['flags'] & flag) for name, flag in FLAGS.items()}}


class Capture:
    """One durable capture attempt, including a lost arm, pulse or close acknowledgement."""
    def __init__(self, backend, target, incarnation, weapon):
        self.b, self.target, self.incarnation, self.weapon = backend, form(target), incarnation, form(weapon)
        self.session, self.state = backend.s, backend.s.state
        self.world = _world(backend)
        self.command = self.state.get('activeSemanticCommandId')
        if type(self.command) is not str or not self.command or int(self.target, 16) >> 24 != 0xFF:
            raise ValueError('Engine hit capture requires a frozen step and a disposable actor reference')
        self.attempts = self.state.setdefault('engineHitAttempts', {})
        self._require_fresh_attempt()
        self.admission = self.state.get('engineHitCapability', {})
        if self.admission.get('world') != self.world:
            self.admission = _admit(backend, self.world)
        self.id, self.arm, self.pulse_start = uuid.uuid4().hex, None, None
        self.finish_attempted = False
        self.record = {'captureId': self.id, 'target': self.target, 'expectedWeapon': self.weapon,
                       'world': self.world, 'module': self.admission['module'], 'commandId': self.command}

    def _require_fresh_attempt(self):
        unresolved = ('intent', 'armed', 'input-attempted', 'uncertain')
        if self.command in self.attempts or any(row['status'] in unresolved for row in self.attempts.values()):
            raise ValueError('Engine hit capture already attempted or unresolved; never replay')

    def _save(self, status, **values):
        self.record.update(status=status, **values)
        self.attempts[self.command] = self.record
        self.session.save()

    def pulse(self, args, *, target_guard=None):
        self._require_fresh_attempt()
        player = self.b.reference_incarnation(PLAYER)
        if self.b.reference_incarnation(self.target) != self.incarnation or _world(self.b) != self.world:
            raise ValueError('Engine hit fixtures changed before arming')
        if (player['sessionId'], player['loadGeneration']) != (self.incarnation['sessionId'], self.incarnation['loadGeneration']):
            raise ValueError('Player and target are from different observer worlds')
        if _image(self.b, self.world) != self.admission['module']:
            raise ValueError('Engine hit provider changed after admission')
        window = min(MAX_WINDOW_MS, int((self.b.remaining() - .25) * 1000))
        if window < 100:
            raise TimeoutError('Insufficient time for a native engine hit capture')
        self._require_fresh_attempt()
        self._save('intent', playerIncarnation=player, targetIncarnation=self.incarnation)
        self.session.log('engine-hit-intent', **self.record)
        try:
            reply = self.b.call(TOOL, {'action': 'arm', 'captureId': self.id, 'targetRef': self.target,
                                       'maximumMs': window})
            _validate_arm(reply, self.world, self.admission, self.id, player['runtimeHandle'],
                          self.target, self.incarnation['runtimeHandle'], window)
            self.arm = reply
            self._save('armed', arm=reply)
            if _world(self.b) != self.world:
                raise ValueError('Owned world changed before the captured attack')
            pulse_backend = self.b
            if target_guard is not None:
                # The final native target sample and pulse share the capture's time budget.
                pulse_backend = self.health_backend()
                pulse_backend.remaining()
                readback = target_guard(pulse_backend)
                self._save('input-attempted', nativeTargetReadback=readback)
            else:
                self._save('input-attempted')
            pulse_start = native.qpc_ticks()
            if not reply['armedQpc'] <= pulse_start < reply['deadlineQpc']:
                raise TimeoutError('Native hit lease elapsed before attack dispatch')
            self.pulse_start = pulse_start
            result = pulse_backend.call('input', args)
            self._save('input-attempted', pulseStartQpc=pulse_start, inputReceipt=result)
            return result
        except Exception as error:
            try:
                self._save('uncertain', reason=str(error))
            except Exception as evidence_error:
                error.add_note('Engine hit evidence persistence failed: ' + str(evidence_error))
            raise

    def health_backend(self):
        if self.arm is None:
            raise ValueError('Engine hit capture was not armed')
        remaining_window = (self.arm['deadlineQpc'] - native.qpc_ticks()) / self.arm['qpcFrequency']
        # Leave the last part of the lease available to close the capture.
        return Backend(self.session, min(self.b.end, time.monotonic() + remaining_window) - .25)

    def _finish(self):
        if self.arm is None or self.finish_attempted:
            raise ValueError('Engine hit capture has no unclosed verified arm')
        self.finish_attempted = True
        return self.b.call(TOOL, {'action': 'finish', 'captureId': self.id})

    def retain_failed_evidence(self, error):
        if self.attempts.get(self.command) is not self.record:
            return
        try:
            self._save('uncertain', reason=str(error))
            self.session.log('engine-hit-unavailable', captureId=self.id, commandId=self.command, reason=str(error))
            if self.arm is not None and not self.finish_attempted:
                receipt = self._finish()
                returned_at = native.qpc_ticks()
                self._save('uncertain', finish=receipt, finishReturnedQpc=returned_at)
        except Exception as cleanup_error:
            error.add_note('Engine hit witness close or evidence failed: ' + str(cleanup_error))

    def close_observation(self):
        """Classify the retained native window without issuing another tool call."""
        if self.arm is None or 'finish' not in self.record or self.pulse_start is None:
            return {'status': 'unavailable'}
        try:
            rows = _validate_close(self.record['finish'], self.arm, self.world, self.pulse_start,
                                   self.record.get('finishReturnedQpc'))
        except ValueError:
            return {'status': 'unusable'}
        return {'status': 'records' if rows else 'empty', 'recordCount': len(rows)}

    def finish(self):
        receipt = self._finish()
        returned_at = native.qpc_ticks()
        self._save('uncertain', finish=receipt, finishReturnedQpc=returned_at)
        if (_world(self.b) != self.world or _image(self.b, self.world) != self.admission['module']
                or self.b.reference_incarnation(self.target) != self.incarnation
                or self.b.reference_incarnation(PLAYER) != self.record['playerIncarnation']):
            raise ValueError('Engine hit witness lost stable owned actor or provider identity')
        event = _matched_event(receipt, self.arm, self.world, self.pulse_start, returned_at, self.weapon)
        self.b.remaining()
        self._save('verified', event=event)
        self.session.log('engine-hit-verified', **self.record)
        return {'event': event, 'captureId': self.id, 'worldEpoch': receipt['worldEpoch'],
                'pulseStartQpc': self.pulse_start, 'closedQpc': receipt['closedQpc'], 'qpcFrequency': receipt['qpcFrequency'],
                'basis': 'matching engine hit in one controlled input window; health measured independently'}
