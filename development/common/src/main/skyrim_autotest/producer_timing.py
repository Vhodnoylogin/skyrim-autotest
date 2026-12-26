"""Correlate explicit provider apply/reset edges with one owned mutation receipt."""

import re

from . import inspect_extension
from .semantic_companion import field, json_equal


FIELD = 'producerTiming'
CAPABILITIES = {'producerTimingContract': 'owned-producer-edges-v1'}
_NONCE = re.compile(r'[0-9a-f]{32}\Z')
_INPUT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')
_BOUND = 2**64


def validate_spec(spec):
    if (type(spec) is not dict or set(spec) != {'schemaVersion', 'nonceArgument', 'nonceInput', 'resultPath'}
            or type(spec['schemaVersion']) is not int or spec['schemaVersion'] != 1
            or type(spec['nonceArgument']) is not int or not 0 <= spec['nonceArgument'] < 12
            or not inspect_extension._name(spec['nonceInput'], _INPUT, 64)
            or not inspect_extension._name(spec['resultPath'], inspect_extension._PATH, 240)):
        raise ValueError('Producer timing requires a versioned nonce argument, inspect input and result path')


def required_capabilities(plan, provider):
    if any(record['export'].get('provider') == provider and FIELD in record.get('effectWitness', {}).get('spec', {})
           for record in plan.values()):
        return CAPABILITIES
    return None


def check_plan(spec, export, action, readback):
    nonce_input = spec['nonceInput']
    property_schema = export['inputSchema']['properties'].get(nonce_input, {})
    if (nonce_input not in export['inputs'] or property_schema.get('type') != 'string'
            or property_schema.get('pattern') != inspect_extension._NONCE_PATTERN
            or export['resultTypes'].get(spec['resultPath']) != 'object'):
        raise ValueError('Producer timing requires a declared operation nonce and object receipt from the pinned provider')
    module = export['providerModule']
    pin = {'basename': module['basename'].casefold(), 'sha256': module['sha256']}
    if pin not in action.get('requiredModules', ()):
        raise ValueError('Producer timing mutation must pin the same native DLL as the observation provider')
    until = readback['args'].get('sampling', {}).get('until')
    if until is not None:
        status = spec['resultPath'] + '.status'
        if (export['resultTypes'].get(status) != 'string'
                or {'path': status, 'equals': 'completed'} not in until.get('assert', ())):
            raise ValueError('Producer timing convergence must wait for the declared completed receipt status')


def _require_nonce(nonce):
    if type(nonce) is not str or _NONCE.fullmatch(nonce) is None:
        raise ValueError('Producer timing requires the exact executor-owned mutation receipt ID')


def bind_arguments(entry, args, spec, nonce):
    _require_nonce(nonce)
    index = spec['nonceArgument']
    if (entry['completion'] != 'native-return' or entry['effect'] != 'mutate' or entry['returnType'] != 'bool'
            or index >= len(args) or index >= len(entry['params']) or entry['params'][index] != 'string'
            or args[index] is not None):
        raise ValueError('Producer timing requires one native Bool mutation and a null reserved String argument')
    result = list(args)
    result[index] = nonce
    return result


def wire_readback(request, spec, nonce):
    key = spec['nonceInput']
    if key in request:
        raise ValueError('Producer timing operation nonce cannot come from the scenario')
    if nonce is None:
        return request
    _require_nonce(nonce)
    return {**request, key: nonce}


def require_acceptance(result):
    if result.get('returnedType') != 'bool' or result.get('returned') is not True:
        raise ValueError('Producer did not acknowledge the timed mutation; never replay it')


def _edge(value, kind):
    if (type(value) is not dict or set(value) != {'kind', 'sequence', 'producerMonotonicNs'}
            or value['kind'] != kind or any(type(value[key]) is not int or not 0 < value[key] < _BOUND
                                            for key in ('sequence', 'producerMonotonicNs'))):
        raise ValueError('Producer timing requires explicit ordered applied and reset events')
    return value['sequence'], value['producerMonotonicNs']


def verify(spec, raw, actor, nonce, baseline, readback):
    """Use source timestamps from one clock, never elapsed time between samples."""
    _require_nonce(nonce)
    if isinstance(raw.get('sample'), dict) and raw['sample'].get('requestNonce') == nonce:
        raise ValueError('Producer operation nonce cannot be the inspect query nonce')
    scope = ('game', 'worldGeneration', 'session', 'epoch', 'clockId')
    if (any(key not in baseline or key not in readback or not json_equal(baseline[key], readback[key]) for key in scope)
            or not all(type(item.get('clock')) is int and 0 < item['clock'] < _BOUND for item in (baseline, readback))):
        raise ValueError('Producer timing snapshots do not share one admitted world and clock')
    try:
        receipt = field(raw, spec['resultPath'])
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise ValueError('Producer did not return a completed timed action receipt') from error
    expected = {'schemaVersion': 1, 'status': 'completed', 'operationNonce': nonce,
                'actor': {'reference': actor['reference'], 'base': actor['base'],
                          'runtimeHandle': actor['incarnation']['runtimeHandle']},
                'sessionId': readback['session'], 'lifecycleEpoch': readback['epoch'], 'clock': readback['clockId']}
    if (type(receipt) is not dict or set(receipt) != expected.keys() | {'edges'}
            or type(receipt['schemaVersion']) is not int or type(receipt['lifecycleEpoch']) is not int
            or not json_equal({key: receipt[key] for key in expected}, expected)
            or type(receipt['actor']['runtimeHandle']) is not int
            or type(receipt['edges']) is not list or len(receipt['edges']) != 2):
        raise ValueError('Producer timing lacks a completed receipt for the exact operation, actor and clock')
    applied_sequence, applied = _edge(receipt['edges'][0], 'applied')
    reset_sequence, reset = _edge(receipt['edges'][1], 'reset')
    if applied_sequence >= reset_sequence or not baseline['clock'] < applied < reset <= readback['clock']:
        raise ValueError('Producer apply/reset events are unordered or outside the original snapshot boundaries')
    return {'schemaVersion': 1, 'sessionId': receipt['sessionId'], 'lifecycleEpoch': receipt['lifecycleEpoch'],
            'clock': receipt['clock'], 'appliedSequence': applied_sequence, 'resetSequence': reset_sequence,
            'appliedMonotonicNs': applied, 'resetMonotonicNs': reset, 'durationNs': reset - applied}
