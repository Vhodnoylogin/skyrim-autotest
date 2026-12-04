"""Compare two original SE engine picks around the separate SKSE cache getter."""
import copy
import math
import time

from . import inspect_extension, se_look
from .actor_domain import returned_form
from .initial_world import completed_transition
from .owned_saves import Events, lifecycle
from .platform import Backend


def _fixture(state, world, reference):
    matches = [(tag, row) for tag, row in state.get('seGameplayFixtures', {}).items()
               if isinstance(row, dict) and row.get('reference') == reference and row.get('status') == 'created'
               and row.get('kind') == 'combat' and row.get('runId') == world['runId']
               and row.get('game') == world['game'] and row.get('worldGeneration') == world['worldGeneration']]
    if len(matches) != 1:
        return None
    tag, row = matches[0]
    if not se_look._id(row.get('base')) or not isinstance(row.get('incarnation'), dict) or not row.get('creationId'):
        raise ValueError('Owned combat fixture identity is incomplete')
    return {'tag': tag, **{key: copy.deepcopy(row[key]) for key in ('reference', 'base', 'creationId', 'incarnation')}}


def _checkpoint(state, world):
    key, transition = completed_transition(state)
    if (state['game'] != world['game'] or state['port'] != world['port'] or state['id'] != world['runId']
            or transition['worldGeneration'] != world['worldGeneration']):
        raise ValueError('Owned world changed during SE pick comparison')
    return key, transition['cursor']


def _read(backend, export, admission, world, fixture, settled, cell, initial=None):
    raw, cursor = inspect_extension.snapshot(
        backend, export, {'targetFormId': fixture['reference']},
        world['game'], world['worldGeneration'], admission)
    sample = se_look.observed_sample(raw, cursor, fixture, initial)
    yaw, pitch = settled['yaw'], settled['pitch']
    forward = (math.sin(yaw) * math.cos(pitch), math.cos(yaw) * math.cos(pitch), math.sin(pitch))
    measured = sample['camera']['forward']
    if (sample['player']['runtimeHandle'] != settled['playerHandle']
            or int(sample['player']['cellFormId'], 16) != cell
            or math.dist(sample['camera']['origin'], settled['position']) > 2
            or se_look._dot(measured, forward) < math.cos(se_look._SETTLED_ANGLE) * math.hypot(*measured)):
        raise ValueError('Native SE pick sample is outside the settled player, cell or camera')
    backend.s.state.setdefault('testExtensionReadCursors', {})[export['provider']] = cursor
    return sample


def _classification(first, last, fixture):
    pick = first['crosshair']
    if pick != last['crosshair'] or first['producerNs'] >= last['producerNs'] or pick['status'] == 'unavailable':
        raise ValueError('Native SE pick is unavailable or changed around the typed cache read')
    if pick['status'] == 'none':
        return 'native-none-cache-occupied'
    same_form = pick['formId'] == fixture['reference']
    same_handle = pick['runtimeHandle'] == fixture['incarnation']['runtimeHandle']
    if same_form != same_handle:
        raise ValueError('Native SE pick FormID and fixture handle disagree')
    return 'engine-and-cache-select-fixture' if same_form else 'native-other-cache-occupied'


def compare(session, world, cell, settled, cached, deadline, read_cache):
    """Collect a diagnostic bracket inside the existing fallback grace."""
    started = time.monotonic()
    end = min(deadline, started + 5)
    result = {'schemaVersion': 1, 'status': 'unavailable', 'startedMonotonic': started,
              'deadlineMonotonic': end, 'settledCamera': settled}
    state = session.state
    backend = Backend(session, end)
    try:
        reference = returned_form(cached['returned'])
        fixture = _fixture(state, world, reference)
        if fixture is None:
            result.update(status='not-applicable', reason='No unique current owned combat fixture matches the cache')
            return result
        result['fixture'] = fixture
        key, cursor = _checkpoint(state, world)
        admitted = state.get('seLookCapability', {})
        if admitted.get('world') != world or not admitted.get('observer'):
            raise ValueError('No retained SE Look admission for the current owned world')
        pins = se_look.policy(state['configuration']['se_look'])
        export = se_look._export(pins['observerSha256'])
        admission = admitted['observer']
        if backend.reference_incarnation(reference) != fixture['incarnation']:
            raise ValueError('Owned combat fixture incarnation changed before the SE pick comparison')
        first = result['nativeBefore'] = _read(backend, export, admission, world, fixture, settled, cell)
        actual_cache = result['typedCache'] = read_cache(backend.call)
        if actual_cache['returned'] is None or returned_form(actual_cache['returned']) != reference:
            raise ValueError('Typed SKSE cache changed after the final observed release pulse')
        last = result['nativeAfter'] = _read(backend, export, admission, world, fixture, settled, cell, first)
        events = Events(backend, cursor, transition_key=key)
        fresh = events.read()
        if (any(lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame')
                or event['topic'] == 'scene.cellLoaded' for event in fresh)
                or _checkpoint(state, world) != (key, cursor)):
            raise ValueError('Owned world transitioned during the SE pick comparison')
        result['lifecycle'] = {'transitionKey': key, 'fromCursor': cursor, 'toCursor': events.cursor}
        if backend.reference_incarnation(reference) != fixture['incarnation']:
            raise ValueError('Owned combat fixture incarnation changed after the SE pick comparison')
        classification = _classification(first, last, fixture)
        completed = time.monotonic()
        if completed >= backend.end:
            raise TimeoutError('SE pick comparison exceeded its diagnostic deadline')
        result.update(status='compared', classification=classification, completedMonotonic=completed)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as error:
        result.update(reason=str(error), errorType=type(error).__name__)
    finally:
        result.setdefault('completedMonotonic', time.monotonic())
    return result
