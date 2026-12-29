"""One observed virtual weapon movement against an owned disposable NPC."""
import copy
import re

from .session_guard import fence_devbench
from . import player_equipment, vr_hand_motion, vr_hand_world, vr_inventory, vr_weapon
from .actor_domain import bounded, form


ACTION = 'swing-vive-weapon'
FIXTURE_REQUIRED = 'Virtual Vive swing requires an earlier nonpersistent fixture in the same world'
_INTENT = 'vrMeleeAttempt'


def planned_request(step):
    if step.get('tool') != 'platform' or step.get('args', {}).get('operation') != 'controller.perform':
        return None
    request = step['args'].get('request', {})
    return request if request.get('action') == ACTION else None


def require_configuration(configuration):
    vr_hand_world.require_configuration(configuration)
    vr_weapon.require_configuration(configuration)


def _motion(request):
    return {'action': vr_hand_motion.ACTION, 'observeWorld': True,
            **{key: request[key] for key in ('hand', 'offsetMetres', 'durationMs')}}


def minimum_seconds(request):
    return vr_hand_motion.minimum_seconds(_motion(request)) + .2


def validate(operation, request):
    if request.get('action') != ACTION:
        return False
    if (operation != 'controller.perform'
            or set(request) != {'action', 'hand', 'slot', 'formId', 'actorTag', 'offsetMetres', 'durationMs'}
            or not vr_inventory.form_id(request['formId'])
            or not isinstance(request['actorTag'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', request['actorTag'])):
        raise ValueError('Virtual Vive swing requires an exact equipped weapon, slot and disposable fixture tag')
    if request['slot'] != 'right':
        raise ValueError('Virtual Vive swing requires the logical primary slot (right)')
    return vr_hand_motion.validate(operation, _motion(request))


def health_sample(raw, target):
    """Read the signed native health payload only for the bound loaded actor."""
    rows = raw.get('refs') if type(raw) is dict else None
    if (type(rows) is not list or len(rows) != 1 or type(rows[0]) is not dict
            or type(raw.get('count')) is not int or raw['count'] != 1):
        raise ValueError('Exact DevBench VR target health observation is unavailable')
    row = rows[0]
    base, cell, actor = (row.get(key) for key in ('base', 'cell', 'actor'))
    if (row.get('formType') != 'ACHR' or form(row.get('formId')) != target['reference']
            or type(base) is not dict or form(base.get('formId')) != target['base']
            or type(cell) is not dict or form(cell.get('formId')) != target['cellFormId']
            or type(actor) is not dict or actor.get('loaded3D') is not True
            or type(actor.get('alive')) is not bool):
        raise ValueError('DevBench VR target health disagrees with the exact loaded fixture or cell')
    return {'healthPoints': bounded(actor.get('health'), -1e7, 1e7), 'alive': actor['alive'], 'raw': raw}


def _health(backend, target):
    return health_sample(backend.call('inspect', {'kind': 'refs', 'formId': target['reference']}), target)


def _weapon(backend, events, request, before=None):
    vr_weapon._clear(backend, events)
    observed = player_equipment.observe(backend)
    equipment = observed['playerEquipment']
    if equipment['settledDrawn'] is not True or equipment[request['slot']] != {
            'formId': request['formId'], 'formType': 'WEAP'}:
        raise ValueError('Virtual Vive swing requires the requested equipped and settled drawn weapon')
    if before is not None and equipment != before['playerEquipment']:
        raise ValueError('The equipped weapon or world changed during the virtual Vive swing')
    return observed


def _fixture(session, tag):
    from .fixture_actors import require_fixture_tag

    entry = require_fixture_tag(session, tag)
    if entry['creationWitness'].get('forcePersist') is not False or 'restorationWitness' in entry:
        raise ValueError(FIXTURE_REQUIRED)
    if _INTENT in entry:
        raise ValueError('One virtual Vive swing per exact fixture. An attempted input is never replayed')
    return entry


def perform(backend, request):
    from .initial_world import guard_checkpoint
    from .world_events import Events

    session = backend.s
    state = session.state
    configuration = state.get('configuration', {})
    vr_hand_motion.require_backend(configuration.get('game_edition', 'vr'),
                                   state.get('driverBackend'), state.get('inputBackend'))
    require_configuration(configuration)
    tag = request['actorTag']
    fixture = _fixture(session, tag)
    before = {}
    with fence_devbench(session):
        world = guard_checkpoint(backend)
        events = Events(backend, world['cursor'], transition_key=world['transitionKey'])

        def prepare(active, baseline):
            route = vr_weapon._route(active)
            primary = 'left' if route['viveReady']['leftHanded'] else 'right'
            if request['hand'] != primary or route['worldCellFormId'] != baseline['player']['cellFormId']:
                raise ValueError('Virtual Vive swing requires the observed primary physical hand in the same cell')
            # Keep the event cursor under the active deadline while preparing emission.
            active_events = Events(active, events.cursor, transition_key=world['transitionKey'])
            weapon = _weapon(active, active_events, request)
            initial = _health(active, baseline['target'])
            active.pause(.2)
            settled = _health(active, baseline['target'])
            same = vr_hand_world.observe(active, baseline, fixture=fixture)
            if any(not sample['alive'] or sample['healthPoints'] < 1 for sample in (initial, settled)):
                raise ValueError('Virtual Vive swing requires a living disposable target before input')
            if abs(settled['healthPoints'] - initial['healthPoints']) > .01:
                raise ValueError('Virtual Vive swing target health changed before input')
            _weapon(active, active_events, request, weapon)
            before.update(settled, initialHealthPoints=initial['healthPoints'], initialRaw=initial['raw'],
                          nativeTarget=same['target'], weapon=weapon, route=route)

            def claim():
                if _fixture(session, tag) is not fixture:
                    raise ValueError('Owned VR melee target changed before input')
                fixture[_INTENT] = {'status': 'intent', 'hand': request['hand'], 'slot': request['slot'],
                                    'formId': request['formId']}
                session.save()

            return same, claim

        result = vr_hand_motion.perform(backend, _motion(request), fixture=fixture, prepare=prepare)
        latest = result['controllerMotion']['worldObservation']['after']
        weapon = _weapon(backend, events, request, before['weapon'])
        route = vr_weapon._route(backend)
        if (route['sampleId'] <= before['route']['sampleId'] or route['viveReady'] != before['route']['viveReady']
                or route['worldCellFormId'] != latest['player']['cellFormId']):
            raise ValueError('The VR primary input route changed during the virtual Vive swing')
        after = _health(backend, latest['target'])
        final = vr_hand_world.observe(backend, latest, fixture=fixture)
        vr_weapon._clear(backend, events)
        after.update(nativeTarget=final['target'], weapon=weapon, route=route)
        result['meleeObservation'] = {
            'actorTag': tag, 'reference': fixture['reference'], 'base': fixture['base'],
            'incarnation': copy.deepcopy(fixture['incarnation']), 'before': before, 'after': after,
            'healthChangePoints': before['healthPoints'] - after['healthPoints'],
        }
        fixture[_INTENT]['status'] = 'observed'
        session.save()
        return result
