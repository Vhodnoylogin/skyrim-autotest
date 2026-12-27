"""Candidate actor/base/morph adapter. Native readback, never command ACKs."""
import math
import re

READS = {'actor-base-identity', 'actor-base-weight', 'body-morph-storage'}
ACTIONS = {'set-race', 'set-sex', 'set-weight', 'set-body-morph', 'update-body-model'}


def observer_request(step):
    """Return the anchor read implicit in a platform actor operation, if any."""
    if step.get('tool') != 'platform':
        return None
    args = step.get('args', {})
    operation, req = args.get('operation'), args.get('request', {})
    if operation == 'player.read':
        ref = '0x00000014'
    elif ((operation == 'world.read' and req.get('quantity') in READS - {'actor-base-identity'})
          or (operation == 'object.perform' and req.get('action') in ACTIONS)):
        ref = req['actor']['reference']
    else:
        return None
    return {'kind': 'world_observer', 'refs': [form(ref)]}


def form(value):
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9a-fA-F]{1,8}', value):
        raise ValueError('Actor domain requires explicit hexadecimal form identity')
    number = int(value, 16)
    if not number: raise ValueError('Null actor identity')
    return f'0x{number:08X}'


def actor_spec(value):
    if not isinstance(value, dict) or set(value) != {'reference', 'base'}:
        raise ValueError('Actor requires exact reference and base')
    return {key: form(value[key]) for key in ('reference', 'base')}


def bounded(value, low, high):
    from .platform_math import finite_number
    return finite_number(value, low, high, 'Actor numeric value unavailable or out of bounds')


def vector(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError('Actual native position/rotation unavailable')
    return [bounded(v, -1e7, 1e7) for v in value]


def reference(call, ref, *, strict=True):
    """One exact DevBench reference, never a partial grid search."""
    return reference_row(call('inspect', {'kind': 'refs', 'formId': ref}), ref, strict=strict)


def reference_row(raw, ref, *, strict=False):
    rows = raw.get('refs') if isinstance(raw, dict) else None
    if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
            or form(rows[0].get('formId')) != form(ref)
            or (strict or 'count' in raw) and (type(raw.get('count')) is not int or raw['count'] != 1)
            or raw.get('truncated', False) is not False or raw.get('incomplete', False) is not False):
        raise ValueError('Exact native reference readback unavailable')
    return rows[0]


def position(state, call, pap, ref):
    from .api_contract import supports
    if supports(state, 'refPose'):
        return vector(reference(call, ref).get('position'))
    return vector([pap('ObjectReference', 'GetPosition' + axis, target=ref) for axis in 'XYZ'])


def pose(backend, ref):
    """Read position and heading on one game-thread task. Papyrus returns degrees."""
    from .api_contract import supports
    state = backend.s.state
    if supports(state, 'refPose'):
        row = reference(backend.call, ref)
        xyz = vector(row.get('position'))
        angle = math.degrees(vector(row.get('rotation'))[2])
    else:
        xyz = position(state, backend.call, backend.pap, ref)
        angle = backend.pap('ObjectReference', 'GetAngleZ', target=ref)
    return xyz, float(bounded(angle, -36000, 36000) % 360)


def validate(operation, req):
    selector = req.get('quantity') if operation == 'world.read' else req.get('action')
    if selector not in READS | ACTIONS: return False
    if operation != ('world.read' if selector in READS else 'object.perform'):
        raise ValueError('Wrong operation for actor selector')
    required = {
        'actor-base-identity': {'quantity', 'record'},
        'actor-base-weight': {'quantity', 'actor'},
        'body-morph-storage': {'quantity', 'actor', 'morph', 'key'},
        'set-race': {'action', 'actor', 'race'},
        'set-sex': {'action', 'actor', 'sex'},
        'set-weight': {'action', 'actor', 'weight', 'units'},
        'set-body-morph': {'action', 'actor', 'morph', 'key', 'value', 'units'},
        'update-body-model': {'action', 'actor'},
    }[selector]
    if set(req) != required: raise ValueError('Unsupported/missing actor request fields')
    if 'actor' in req: actor_spec(req['actor'])
    if 'record' in req:
        record = req['record']
        if (not isinstance(record, dict) or set(record) != {'plugin', 'localFormId'} or
                not isinstance(record['plugin'], str) or
                not re.fullmatch(r'[A-Za-z0-9 _.-]+\.(esm|esp)', record['plugin'], re.I) or
                int(form(record['localFormId']), 16) > 0xFFFFFF):
            raise ValueError('Actor base record requires plugin and local form ID')
    if 'race' in req: form(req['race'])
    if 'sex' in req and req['sex'] not in ('male', 'female'): raise ValueError('Unknown actor sex')
    if selector == 'set-sex' and actor_spec(req['actor'])['reference'] != '0x00000014':
        raise ValueError('Native sex toggle currently qualified only for disposable player')
    for key in ('morph', 'key'):
        if key in req and (not isinstance(req[key], str) or not re.fullmatch(r'[A-Za-z0-9 _.-]{1,96}', req[key])):
            raise ValueError('Invalid morph/key name')
    if 'weight' in req:
        bounded(req['weight'], 0, 100)
        if req['units'] != 'Skyrim actor-base weight 0..100': raise ValueError('Wrong weight units')
    if 'value' in req:
        bounded(req['value'], -10, 10)
        if req['units'] != 'dimensionless morph coefficient': raise ValueError('Wrong morph units')
    return True


def returned_form(value):
    if not isinstance(value, dict): raise ValueError('Native form result unavailable')
    return form(value.get('formId'))


def anchor(b, ref):
    raw = b.call('inspect', {'kind': 'world_observer', 'refs': [ref]})
    return anchor_result(raw, ref)


def anchor_result(raw, ref):
    rows = raw.get('refs') if isinstance(raw, dict) else None
    if not isinstance(rows, list) or raw.get('ok') is not True or len(rows) != 1 or not isinstance(rows[0], dict):
        raise ValueError('Actor observer unavailable')
    row = rows[0]
    ident = row.get('identity')
    if (not isinstance(ident, dict) or row.get('status') != 'available' or row.get('deleted') is not False or
            row.get('disabled') is not False or form(ident.get('form')) != ref or
            type(row.get('loaded3D')) is not bool or
            type(ident.get('runtimeHandle')) is not int or ident['runtimeHandle'] <= 0 or
            type(raw.get('loadGeneration')) is not int or type(ident.get('loadGeneration')) is not int or
            ident['loadGeneration'] != raw['loadGeneration'] or
            not isinstance(raw.get('sessionId'), str) or not raw['sessionId']):
        raise ValueError('Actor incarnation/session/generation unavailable')
    return {'sessionId': raw['sessionId'], 'loadGeneration': raw['loadGeneration'],
            'runtimeHandle': ident['runtimeHandle']}, row, raw


def base_state(b, base):
    sex = b.pap('ActorBase', 'GetSex', target=base)
    if type(sex) is not int or sex not in (0, 1): raise ValueError('Native actor-base sex unavailable')
    race = returned_form(b.pap('ActorBase', 'GetRace', target=base))
    weight = bounded(b.pap('ActorBase', 'GetWeight', target=base), 0, 100)
    return {'sex': ('male', 'female')[sex], 'race': race, 'weight': weight}


def observe_actor(b, spec):
    spec = actor_spec(spec); ref = spec['reference']
    before, row, raw = anchor(b, ref)
    # Both SE and VR Observer reference snapshots copy the native base identity.
    # The stock GetActorBase Papyrus wrapper can stall after a race transition.
    # Missing native evidence refuses explicitly; it never falls back to the VM.
    try:
        base = form(row.get('baseForm'))
    except ValueError:
        raise ValueError('Native observed actor base identity unavailable') from None
    if base != spec['base']: raise ValueError('Observed actor base differs from required identity')
    result = dict(reference=ref, base=base, loaded3D=row['loaded3D'], **base_state(b, base))
    # Actor race can differ from its base during transformations.
    result['race'] = returned_form(b.pap('Actor', 'GetRace', target=ref))
    after, final_row, final = anchor(b, ref)
    if before != after: raise ValueError('Actor incarnation changed across native observation')
    try:
        final_base = form(final_row.get('baseForm'))
    except ValueError:
        raise ValueError('Native observed actor base identity unavailable') from None
    if final_base != base: raise ValueError('Observed actor base differs across native observation')
    result['loaded3D'] = row['loaded3D'] and final_row['loaded3D']
    b.s.log('platform-actor-observation', actor=result, incarnation=after,
            sampleId=final.get('sampleId'), atomicSnapshot=False)
    return {'actor': result, 'incarnation': after, 'providerObservation': raw}


def observe(b, req):
    kind = req['quantity']
    if kind == 'actor-base-identity':
        spec = req['record']
        base = b.resolve({'plugin': spec['plugin'], 'localId': f'{int(spec["localFormId"],16):06X}'})
        return {'actorBase': dict(base=base, **base_state(b, base))}
    result = observe_actor(b, req['actor'])
    if kind == 'body-morph-storage':
        value = b.pap('NiOverride', 'GetBodyMorph', [{'form': result['actor']['reference']}, req['morph'], req['key']])
        bounded(value, -1000000, 1000000)
        if anchor(b, result['actor']['reference'])[0] != result['incarnation']:
            raise ValueError('Actor incarnation changed across morph read')
        result['morph'] = {'value': value}
    return result


def perform(b, req):
    before = observe_actor(b, req['actor']); actor = before['actor']
    if actor['loaded3D'] is not True: raise ValueError('Actor mutation requires loaded 3D')
    ref, base = actor['reference'], actor['base']; action = req['action']
    if action == 'set-race':
        b.pap('Actor', 'SetRace', [{'form': form(req['race'])}], ref)
    elif action == 'set-sex' and actor['sex'] != req['sex']:
        receipt = b.call('console', {'action': 'exec', 'command': 'player.sexchange', 'capture': True})
        if receipt.get('completed') is not True or receipt.get('queued') is not False:
            raise ValueError('Sex-change native execution fence unavailable; never replay')
    elif action == 'set-weight':
        b.pap('ActorBase', 'SetWeight', [float(req['weight'])], base)
    elif action == 'set-body-morph':
        b.pap('NiOverride', 'SetBodyMorph', [{'form': ref}, req['morph'], req['key'], float(req['value'])])
    elif action == 'update-body-model':
        b.pap('NiOverride', 'UpdateModelWeight', [{'form': ref}])
    # Repeated reads only. The mutation above is executed at most once.
    while True:
        result = observe_actor(b, req['actor']); now = result['actor']
        if result['incarnation'] != before['incarnation']:
            raise ValueError('Actor incarnation changed during mutation')
        matched = now['loaded3D'] is True
        if action == 'set-race': matched &= now['race'] == form(req['race'])
        if action == 'set-sex': matched &= now['sex'] == req['sex']
        if action == 'set-weight': matched &= abs(now['weight'] - req['weight']) <= 1e-6
        if action == 'set-body-morph':
            value = b.pap('NiOverride', 'GetBodyMorph', [{'form': ref}, req['morph'], req['key']])
            bounded(value, -1000000, 1000000)
            matched &= abs(value - req['value']) <= 1e-6
            result['morph'] = {'value': value}
            if anchor(b, ref)[0] != before['incarnation']:
                raise ValueError('Actor incarnation changed across morph mutation readback')
        if matched:
            result['action'] = {'completed': True}
            result['completionBasis'] = ('Native Papyrus callback and loaded actor readback; model update is function completion, not renderer/mesh deformation proof')
            b.s.log('platform-actor-action-completed', request=req, observation=result)
            return result
        b.pause(.2)
