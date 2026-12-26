"""Canonical inputs for the native timed example in a full-cycle run."""

import re
from pathlib import PureWindowsPath

from .semantic_companion import canonical_hash as digest
from .restart_budget import step_identity
from .semantic_companion import json_equal
from .scenarios import VR_PROBE_KINDS


TIMED_DLL = 'AutotestTimedActionExample.dll'
TIMED_EXTENSION = 'example.owned-timed-action'
TIMED_SCRIPT = 'AutotestTimedExample'
TIMED_BASE = '0x00013475'
VERSION = '1.0.0'
PROVIDER = 'autotest_example_timing'
BINDING_ID = 'example.start-timed-alpha'
DURATION_NS = 120_000_000
SCHEMA_SHA256 = '66d73d00873a362e4e716b6915329ad427473f6fabdafba6410a79741d9c2e7f'

SE_SHUTDOWN_ANCHOR = {
    'name': 'Return the owned post-load player to the prepared QASmoke anchor',
    'tool': 'platform', 'timeout': 24,
    'args': {'operation': 'object.perform', 'request': {
        'domain': 'se-gameplay', 'action': 'prepare-shutdown-anchor'}},
    'assert': [{'path': 'anchor.prepared', 'equals': True}],
}


def inputs(schema, dll_hash):
    binding = {'id': BINDING_ID, 'script': TIMED_SCRIPT, 'function': 'StartPulse',
               'scope': 'global', 'params': ['actor', 'string'], 'returnType': 'bool', 'effect': 'mutate',
               'actorSelf': False, 'actorArgs': [0], 'raceArgs': [], 'completion': 'native-return'}
    exports = {
        'spawn': {'kind': 'fixture-npc'},
        'measure': {'kind': 'devbench-inspect', 'provider': PROVIDER,
                    'providerVersion': VERSION, 'providerModule': {'basename': TIMED_DLL, 'sha256': dll_hash},
                    'inputSchema': schema, 'inputs': ['targetFormId', 'operationNonce'],
                    'responseContract': 'owned-snapshot-v2', 'resultTypes': {
                        'actor.reference': 'string', 'actor.base': 'string', 'actor.runtimeHandle': 'integer',
                        'actor.alpha': 'number', 'timing': 'object', 'timing.status': 'string'}},
        'start': {'kind': 'native-binding', 'binding': binding,
                  'requiredModules': [{'basename': TIMED_DLL.lower(), 'sha256': dll_hash}]},
    }

    policy = {'nativeBindings': {'schemaVersion': 1, 'fixtureActorBases': [TIMED_BASE],
                                 'allowedRaceForms': [], 'bindings': [binding]}}
    return exports, steps(), policy


def steps():
    def step(name, operation, request, timeout=20, **outcome):
        return {'name': name, 'tool': 'test-extension', 'timeout': timeout, 'args': {
            'extension': TIMED_EXTENSION, 'version': VERSION, 'operation': operation, 'request': request}, **outcome}

    tag = 'TimedAlphaNpc'
    sequence = [
        step('Create one disposable QASmoke NPC', 'spawn', {
            'tag': tag, 'base': TIMED_BASE, 'forwardGameUnits': 80, 'rightGameUnits': 0}, observe=True),
        step('Read the original actor alpha', 'measure', {},
             **{'assert': [{'path': 'result.actor.alpha', 'equals': 1.0}]}),
        step('Start the provider-owned alpha pulse once', 'start', {'args': [{'fixtureTag': tag}, None]}, observe=True),
        step('Verify the native apply and reset edges and restored actor alpha', 'measure', {}, timeout=14),
    ]
    sequence[3]['args'].update(effectWitness={
        'fixtureTag': tag, 'referenceInput': 'targetFormId',
        'paths': {'reference': 'actor.reference', 'base': 'actor.base', 'runtimeHandle': 'actor.runtimeHandle',
                  'value': 'actor.alpha'},
        'producerTiming': {'schemaVersion': 1, 'nonceArgument': 1, 'nonceInput': 'operationNonce', 'resultPath': 'timing'},
    }, sampling={'samples': 4, 'intervalSeconds': .2, 'until': {
        'identityPaths': ['actor.runtimeHandle'], 'consecutiveSamples': 1,
        'assert': [{'path': 'timing.status', 'equals': 'completed'}],
    }})
    sequence[3]['assert'] = [{'path': 'result.convergence.status', 'equals': 'matched'},
                             {'path': 'evidence.effectWitness.afterValue', 'equals': 1.0},
                             {'path': 'evidence.effectWitness.producerTiming.durationNs', 'min': DURATION_NS}]
    return sequence


def span(scenario):
    """Locate the exact timed appendix in the section executed by this edition."""
    if type(scenario) is not dict:
        return None
    section = 'postSteps' if scenario.get('kind') in VR_PROBE_KINDS else 'steps'
    declared = scenario.get(section, [])
    appendix = steps()
    if type(declared) is list:
        end = len(declared)
        if section == 'steps' and declared and json_equal(declared[-1], SE_SHUTDOWN_ANCHOR):
            end -= 1
        first = end - len(appendix)
        if first >= 0 and json_equal(declared[first:end], appendix):
            return section, first, end - 1
    return None


def require_plan(configuration, scenario, plan):
    from .effect_witness import plan as effect_plan
    from .launch_vfs import configured_plan
    from .native_session import settings

    section, first, last = span(scenario)
    record = plan[f'{section}:{last}']
    manifest_sha = record['manifestSha256']
    provider = record['export']
    schema, dll = provider['inputSchema'], provider['providerModule']['sha256']
    if (digest(schema) != SCHEMA_SHA256 or not re.fullmatch(r'[0-9a-f]{64}', dll)
            or not re.fullmatch(r'[0-9a-f]{64}', manifest_sha)
            or sum(row['sha256'] == manifest_sha for row in configuration['test_extensions']) != 1):
        raise ValueError('Timed qualification requires the exact native example schema, DLL and manifest pins')
    exports, _, policy = inputs(schema, dll)
    slots = [(section, index, scenario[section][index]) for index in range(first, last + 1)]
    effects = effect_plan(slots)
    for section, index, step in slots:
        key = f'{section}:{index}'
        args = step['args']
        operation = args['operation']
        expected = {'step': step_identity(section, index, step), 'abiVersion': 1, 'extension': TIMED_EXTENSION,
                    'version': VERSION, 'operation': operation, 'manifestSha256': manifest_sha,
                    'export': exports[operation]}
        if key in effects:
            expected['effectWitness'] = effects[key]
        if operation == 'measure':
            expected['request'] = args['request']
            if 'sampling' in args:
                expected['convergence'] = args['sampling']
        if not json_equal(expected, plan[key]):
            raise ValueError('Timed qualification plan differs from the native example at ' + key)
    approved = settings(configuration).get('nativeBindings') or {}
    expected_binding = policy['nativeBindings']['bindings'][0]
    if (TIMED_BASE not in approved.get('fixtureActorBases', ())
            or not any(json_equal(binding, expected_binding) for binding in approved.get('bindings', ()))):
        raise ValueError('Timed qualification lacks the exact native binding and disposable actor policy')

    dll_path = PureWindowsPath('SKSE/Plugins') / TIMED_DLL
    script_path = PureWindowsPath('Scripts') / (TIMED_SCRIPT + '.pex')
    staged = configuration.get('staged_plugins', ())

    def staged_hash(path):
        hashes = [row['sha256'] for row in staged if PureWindowsPath(row['destination']) == path]
        if len(hashes) != 1:
            raise ValueError('Timed qualification requires one staged file for ' + path.as_posix())
        return hashes[0]

    if staged_hash(dll_path) != dll:
        raise ValueError('Timed qualification DLL does not match its staged image')
    script_sha = staged_hash(script_path)
    vfs = {PureWindowsPath(pin['path']): pin for pin in configured_plan(configuration)}
    if vfs.get(script_path, {}).get('sha256') != script_sha:
        raise ValueError('Timed qualification requires the exact staged Papyrus script in the prelaunch VFS plan')
    return {'manifestSha256': manifest_sha, 'dllSha256': dll, 'scriptSha256': script_sha}
