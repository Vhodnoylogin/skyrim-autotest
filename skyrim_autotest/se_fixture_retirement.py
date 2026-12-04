"""Retire one currently selected disposable combat fixture without deleting it."""
import math
import re
import time

from . import menu_pick_comparison, se_gameplay
from .actor_domain import form
from .interactive_bindings import _metadata


STAGE = 'crosshairFixtureMove'
SECONDS = 8
MIN_DISTANCE = 200
MAX_DISTANCE = 320
MIN_REAR_CLEARANCE = 30
MOVE = {'script': 'ObjectReference', 'function': 'MoveTo', 'scope': 'member',
        'params': ['objectreference', 'float', 'float', 'float', 'bool'], 'returnType': 'none'}


def _delta(target, origin):
    return [value - start for value, start in zip(target, origin)]


def _rear_clearance(destination, before, camera, target):
    center = [p + shift for p, shift in zip(destination, _delta(target['center'], before))]
    depth = sum(delta * axis for delta, axis in zip(_delta(center, camera['origin']), camera['forward']))
    return -depth - target['radius']


def _destination(state, world, cell, view, before, selected):
    player = view['playerPosition']
    choices = []
    for motion in state.get('seMotionAttempts', {}).values():
        if (not isinstance(motion, dict) or motion.get('evidenceVersion') != 1
                or motion.get('world') != world or motion.get('status') != 'completed'
                or motion.get('keyboardNeutral') is not True):
            continue
        epoch = motion.get('baseline', {}).get('epoch')
        for sample in motion.get('heldSamples', []):
            if (sample.get('player') != se_gameplay.PLAYER or sample.get('base') != '0x00000007'
                    or sample.get('handle') != view['playerHandle'] or sample.get('cell') != cell
                    or sample.get('worldspace') != '0x00000000' or sample.get('swimming') is not False
                    or type(sample.get('epoch')) is not int or sample['epoch'] != epoch
                    or type(sample.get('sequence')) is not int or not sample.get('nonce')):
                continue
            try:
                point = se_gameplay._vector(sample.get('position'))
            except ValueError:
                continue
            horizontal = math.hypot(point[0] - player[0], point[1] - player[1])
            if not MIN_DISTANCE <= horizontal <= MAX_DISTANCE or abs(point[2] - player[2]) > 4:
                continue
            clearance = _rear_clearance(point, before, selected['camera'], selected['target'])
            if clearance >= MIN_REAR_CLEARANCE:
                choices.append((clearance, {'actionId': motion['actionId'], 'sample': sample, 'position': point}))
    if not choices:
        raise ValueError('No witnessed same-floor position behind the SE camera for fixture relocation')
    clearance, best = max(choices, key=lambda item: item[0])
    return {**best, 'rearClearanceGameUnits': clearance}


def _owned_fixture(backend, world, fixture, cell):
    state = backend.s.state
    row = state.get('seGameplayFixtures', {}).get(fixture['tag'])
    if (menu_pick_comparison._fixture(state, world, fixture['reference']) != fixture or not row
            or row.get('baseType') != 'NPC_' or row.get('steps', {}).get('PlaceAtMe') != 'returned'
            or not re.fullmatch('[0-9a-f]{32}', fixture['creationId'])
            or not re.fullmatch('0xFF[0-9A-F]{6}', fixture['reference'])):
        raise ValueError('The selected actor is not the original disposable SE combat fixture')
    if backend.reference_incarnation(fixture['reference']) != fixture['incarnation']:
        raise ValueError('SE combat fixture incarnation changed before relocation evidence')
    native = se_gameplay._ref(backend, fixture['reference'])
    if (native.get('formType') != 'ACHR' or native.get('actor', {}).get('loaded3D') is not True
            or form(native.get('base', {}).get('formId')) != fixture['base']
            or form(native.get('cell', {}).get('formId')) != cell):
        raise ValueError('SE combat fixture is not the same loaded actor in its original cell')
    return se_gameplay._vector(native.get('position'))


def relocate(backend, world, cell, settled, comparison, receipt, observe, read_cache, mutate):
    if (comparison.get('status') != 'compared' or comparison.get('classification') != 'engine-and-cache-select-fixture'
            or 'fixtureRelocation' in receipt):
        raise ValueError('No unique agreed terminal selection for SE fixture relocation')
    fixture = comparison['fixture']
    cell_form = f'0x{cell:08X}'
    before = _owned_fixture(backend, world, fixture, cell_form)
    destination = _destination(backend.s.state, world, cell_form, settled, before, comparison['nativeAfter'])
    result = {'schemaVersion': 1, 'status': 'prepared', 'fixture': fixture, 'beforePosition': before,
              'destination': destination, 'deadlineMonotonic': backend.end, 'observations': []}
    receipt['fixtureRelocation'] = result
    result['metadata'] = _metadata(backend, MOVE)
    backend.s.save()

    # Reconfirm the occupied selection and actor on this owned world immediately
    # before submitting the existing typed, single-dispatch menu action. FormID
    # lookup and the native identity observations are separate operations.
    def guard():
        latest = observe()
        se_gameplay._require_neutral_keyboard(backend)
        fresh = menu_pick_comparison.compare(
            backend.s, world, cell, latest, comparison['typedCache'], backend.end, read_cache)
        result['reconfirmed'] = fresh
        now = _owned_fixture(backend, world, fixture, cell_form)
        if (fresh.get('status') != 'compared' or fresh.get('classification') != comparison['classification']
                or fresh.get('fixture') != fixture or math.dist(now, before) > 1
                or _rear_clearance(destination['position'], now, fresh['nativeAfter']['camera'],
                                   fresh['nativeAfter']['target']) < MIN_REAR_CLEARANCE):
            raise ValueError('SE fixture or selected camera evidence changed before MoveTo')
        if math.dist(latest['playerPosition'], settled['playerPosition']) > 1:
            raise ValueError('SE player moved before fixture relocation')

    offsets = _delta(destination['position'], settled['playerPosition'])
    wire = {'action': 'call', 'script': MOVE['script'], 'function': MOVE['function'],
            'args': [{'form': se_gameplay.PLAYER}, *offsets, False], 'self': {'form': fixture['reference']},
            'timeoutMs': min(1500, int(backend.remaining() * 1000))}
    answer = mutate(STAGE, 'papyrus', wire, action_call=backend.call, guard=guard)
    if (not isinstance(answer, dict) or answer.get('called') is not True or 'returned' not in answer
            or str(answer.get('returnedType', '')).casefold() != 'none' or answer['returned'] is not None):
        raise ValueError('SE fixture MoveTo did not return its typed acknowledgement; no replay')
    for attempt in range(2):
        observe()
        actual = _owned_fixture(backend, world, fixture, cell_form)
        if (math.dist(actual, destination['position']) > 4 or
                (attempt and math.dist(actual, result['observations'][0]['position']) > 1)):
            raise ValueError('SE fixture did not settle at the witnessed relocation position')
        result['observations'].append({'position': actual, 'observedMonotonic': time.monotonic()})
        backend.s.save()
        if attempt == 0:
            backend.pause(.2)
    result['status'] = 'observed'
    backend.s.save()
