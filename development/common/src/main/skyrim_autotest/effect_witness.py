"""Link a declared observation, guarded mutation, and independent readback."""

import re

from . import actor_domain, fixture_actors, inspect_extension, producer_timing
from .qualification_steps import read_step_receipt
from .semantic_companion import canonical_hash as digest
from .scenario_evidence import journal_context
from .semantic_companion import field, json_equal, result_type


FIELD = 'effectWitness'
_ROLES = ('baseline', 'mutation', 'readback')
_PATHS = {'reference', 'base', 'runtimeHandle', 'value'}
_COMPARISONS = {'equals', 'min', 'max'}


def declare(step):
    spec = step['args'][FIELD]
    if (type(spec) is not dict or set(spec) - {producer_timing.FIELD} != {'fixtureTag', 'referenceInput', 'paths'}
            or type(spec['fixtureTag']) is not str or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', spec['fixtureTag'])
            or type(spec['referenceInput']) is not str or not spec['referenceInput']
            or type(spec['paths']) is not dict or set(spec['paths']) != _PATHS
            or any(not inspect_extension._name(path, inspect_extension._PATH, 256) for path in spec['paths'].values())
            or len(set(spec['paths'].values())) != len(_PATHS)):
        raise ValueError('Effect witness requires an owned actor tag, a reference input and distinct typed result paths')
    if producer_timing.FIELD in spec:
        timing = spec[producer_timing.FIELD]
        producer_timing.validate_spec(timing)
        if timing['nonceInput'] == spec['referenceInput'] or timing['resultPath'] in spec['paths'].values():
            raise ValueError('Producer timing needs separate nonce and receipt fields')
    if not any(rule.get('path') in ('evidence.effectWitness.afterValue', 'evidence.effectWitness.delta')
               and _COMPARISONS & rule.keys() for rule in step.get('assert', ())):
        raise ValueError('Effect witness requires a readback assertion on afterValue or delta')


def plan(ordered):
    parts = {}
    for section, index, step in ordered:
        args = step.get('args')
        if step.get('tool') != 'test-extension' or type(args) is not dict or FIELD not in args:
            continue
        declare(step)
        if index < 2:
            raise ValueError('Effect witness needs adjacent baseline and mutation steps before readback')
        for offset, role in enumerate(_ROLES):
            key = f'{section}:{index - 2 + offset}'
            if key in parts:
                raise ValueError('Effect witness groups cannot reuse a step')
            parts[key] = {'role': role, 'readbackIndex': index, 'spec': args[FIELD]}
    return parts


def wire(export, request, spec, reference, *, operation_nonce=None):
    name = spec['referenceInput']
    if export['responseContract'] != 'owned-snapshot-v2':
        raise ValueError('Effect witness actor inputs require owned-snapshot-v2')
    if name in request or name not in export['inputs']:
        raise ValueError('Effect witness must supply an executor-owned declared reference input')
    schema = export['inputSchema']['properties'][name]
    if producer_timing.FIELD in spec:
        request = producer_timing.wire_readback(request, spec[producer_timing.FIELD], operation_nonce)
    for value in (reference, int(reference, 16)):
        if inspect_extension._matches(schema, value):
            return {**request, name: value}
    raise ValueError('Effect witness input schema cannot accept the owned actor reference')


def check_plan(parts, records, scenario):
    if parts.keys() - records.keys():
        raise ValueError('Effect witness requires three declared extension steps')
    for key, part in parts.items():
        if part['role'] != 'readback':
            continue
        section, end = key.split(':')
        index = int(end)
        before, action, after = (records[f'{section}:{i}'] for i in range(index - 2, index + 1))
        export = after['export']
        match_fields = ('extension', 'version', 'operation', 'manifestSha256', 'request', 'export')
        if (export['kind'] != inspect_extension.KIND or export['responseContract'] != 'owned-snapshot-v2'
                or any(not json_equal(before.get(k), after.get(k)) for k in match_fields)
                or 'sampling' in scenario[section][index - 2]['args']):
            raise ValueError('Effect witness requires matching owned-snapshot-v2 reads and a single baseline')
        paths = part['spec']['paths']
        types = export['resultTypes']
        value_type = types.get(paths['value'])
        if (any(types.get(paths[k]) not in ('integer', 'string') for k in ('reference', 'base'))
                or types.get(paths['runtimeHandle']) != 'integer'
                or value_type not in ('boolean', 'integer', 'number', 'string')):
            raise ValueError('Effect witness cannot bind undeclared identity or value types')
        if value_type not in ('integer', 'number') and any(rule.get('path') == 'evidence.effectWitness.delta'
                                                          for rule in scenario[section][index]['assert']):
            raise ValueError('Effect witness delta assertions require a declared numeric value')
        binding = action['export'].get('binding', {})
        request = scenario[section][index - 1]['args']['request']
        targets = [request['args'][i] for i in binding.get('actorArgs', ())]
        if binding.get('actorSelf'):
            targets.append(request['self'])
        if (action['export']['kind'] != 'native-binding' or binding.get('effect') != 'mutate'
                or binding.get('completion') != 'native-return' or targets != [{'fixtureTag': part['spec']['fixtureTag']}]):
            raise ValueError('Effect witness requires a native-return mutation of exactly its declared actor fixture')
        if producer_timing.FIELD in part['spec']:
            producer_timing.check_plan(part['spec'][producer_timing.FIELD], export, action['export'],
                                       scenario[section][index])


def _actor(session, spec):
    tag = spec['fixtureTag']
    verified = fixture_actors.require_fixture_tag(session, tag)
    actor = actor_domain.actor_spec({'reference': verified['reference'], 'base': verified['base']})
    incarnation = verified.get('incarnation')
    if (type(incarnation) is not dict or not incarnation.get('sessionId')
            or type(incarnation.get('loadGeneration')) is not int or incarnation['loadGeneration'] < 0
            or type(incarnation.get('runtimeHandle')) is not int or incarnation['runtimeHandle'] <= 0):
        raise ValueError('Effect witness requires the owned native actor incarnation')
    return {'tag': tag, 'creationId': verified['creationId'], **actor, 'incarnation': dict(incarnation)}


def _prior(session, section, index, evidence):
    prefix = f'scenario-step-{section}-{index:03d}-'
    paths = list(session.dir.glob(prefix + '*.receipt.json'))
    if len(paths) != 1:
        raise ValueError('Effect witness needs one original completed receipt for ' + section + ':' + str(index))
    state = session.state
    declared = state['scenario'][section][index]
    slot = read_step_receipt(session.dir, paths[0], section, index, declared, state['id'])
    original = slot['raw']['evidence']
    record = state['testExtensionPlan'][f'{section}:{index}']
    identity = {k: record[k] for k in ('extension', 'version', 'operation', 'abiVersion')}
    world_keys = ('runId', 'scenarioSha256', 'game', 'worldGeneration', 'gameEdition', 'port')
    if (any(not json_equal(original.get(k), evidence[k]) for k in world_keys)
            or not json_equal(slot['raw']['extension'], identity)
            or not json_equal(original.get('step'), record['step']) or not json_equal(record['step'], slot['proof']['step'])
            or original.get('manifestSha256') != record['manifestSha256']):
        raise ValueError('Effect witness receipt refers to another run, world, manifest or step (including its DevBench endpoint)')
    return slot


def _link(slot):
    proof = slot['proof']
    return {key: proof[key] for key in ('step', 'receiptId', 'receipt', 'response')}


def _form(value):
    if type(value) is int:
        return actor_domain.form(f'0x{value:08X}')
    return actor_domain.form(value)


def sample_value(paths, raw, actor):
    if (any(_form(field(raw, paths[k])) != actor[k] for k in ('reference', 'base'))
            or not json_equal(field(raw, paths['runtimeHandle']), actor['incarnation']['runtimeHandle'])):
        raise ValueError('Effect witness observation is for a different native actor')
    return field(raw, paths['value'])


def mutation_actor(result, actor):
    rows = result.get('actors', ())
    invocation = result.get('invocation')
    if (result.get('effect') != 'mutate' or result.get('domainCompletion') != 'unverified' or len(rows) != 1
            or any(rows[0]['actor'].get(k) != actor[k] for k in ('reference', 'base'))
            or not json_equal(rows[0].get('incarnation'), actor['incarnation'])
            or type(invocation) is not dict or set(invocation) != {'requestSha256', 'responseSha256'}
            or any(type(value) is not str or not re.fullmatch(r'[0-9a-f]{64}', value) for value in invocation.values())):
        raise ValueError('Effect witness guarded mutation did not return the declared native actor')


def bind(session, part, evidence):
    actor = _actor(session, part['spec'])
    ar = {'schemaVersion': 1, 'role': part['role'], 'actor': actor}
    scope = journal_context(session)
    if scope is None or scope['requestAttempt'] != 1:
        raise ValueError('Effect witness requires one active scenario step receipt')
    ar['receiptId'] = scope['receiptId']
    timed = producer_timing.FIELD in part['spec']
    if part['role'] == 'baseline':
        return ar, None
    section, end = evidence['step']['section'], part['readbackIndex']
    before = _prior(session, section, end - 2, evidence)
    raw = before['raw']
    marker = raw['evidence'][FIELD]
    value = sample_value(part['spec']['paths'], raw['result'], actor)
    if (marker['role'] != 'baseline' or marker['receiptId'] != before['proof']['receiptId']
            or not json_equal(marker['actor'], actor) or not json_equal(marker['value'], value)):
        raise ValueError('Effect witness baseline differs from the original actor measurement')
    ar.update(baseline=_link(before), beforeValue=value)
    if timed and part['role'] == 'mutation':
        ar['operationNonce'] = ar['receiptId']
    if part['role'] == 'readback':
        mutation = _prior(session, section, end - 1, evidence)
        mutation_actor(mutation['raw']['result'], actor)
        binding = session.state['testExtensionPlan'][f'{section}:{end - 1}']['export']['binding']
        marker = mutation['raw']['evidence'][FIELD]
        if (mutation['raw']['result']['bindingId'] != binding['id'] or marker['role'] != 'mutation'
                or marker['receiptId'] != mutation['proof']['receiptId']
                or not json_equal(marker['actor'], actor) or digest(marker['baseline']) != digest(ar['baseline'])
                or not json_equal(marker['beforeValue'], value) or before['finished'] > mutation['started']):
            raise ValueError('Effect witness mutation receipt does not follow the original baseline')
        ar['mutation'] = _link(mutation)
        if timed:
            ar['operationNonce'] = ar['mutation']['receiptId']
            if marker.get('operationNonce') != ar['operationNonce']:
                raise ValueError('Producer timing mutation receipt has a different operation nonce')
            producer_timing.require_acceptance(mutation['raw']['result'])
    return ar, raw['evidence']['provider']


def after_value(proof, value):
    proof['afterValue'] = value
    before = proof['beforeValue']
    if result_type(value, 'number') and result_type(before, 'number'):
        delta = value - before
        if not result_type(delta, 'number'):
            raise ValueError('Effect witness delta is not a finite numeric measurement')
        proof['delta'] = delta
