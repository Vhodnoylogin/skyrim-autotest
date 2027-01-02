"""Corroborate a pinned raw inspect step after a verified owned load."""
import re
from collections import defaultdict

from . import inspect_dependencies, inspect_extension, inventory_events
from .qualification_modules import require_image
from .qualification_run import _require, archived_evidence_marker
from .semantic_companion import canonical_hash as digest
from .save_archive import _checkpoint, _kind, _one, _tool
from .semantic_companion import json_equal
from .scenarios import first_step_failure


_REQUEST_ID = re.compile(r'[0-9a-f]{32}\Z')
_STARTED = 'inspect-dependency-admission-started'
_ADMITTED = 'inspect-dependencies-admitted'
_OBSERVED = 'inspect-dependency-observed'


def _same_world(guard, world):
    return (json_equal(guard.get('game'), world['game'])
            and json_equal(guard.get('generation'), world['worldGeneration'])
            and type(guard.get('cursor')) is int and guard['cursor'] >= 0
            and guard.get('basis') == 'ownedLoadTransition and contiguous native lifecycle; old probe remains invalid')


def _require_endpoint(row, port, required, source):
    if required or 'port' in row:
        observed = row.get('port')
        _require(type(observed) is int and observed == port,
                 f'{source} lacks the original owned DevBench port')


def _wire(row, request, ids, port, endpoint_required):
    identifier = row.get('clientRequestId')
    _require(row['kind'] == 'tool' and json_equal(row['args'], request)
             and type(identifier) is str and _REQUEST_ID.fullmatch(identifier) and identifier not in ids,
             'Inspect uses a missing, different or repeated native request')
    _require_endpoint(row, port, endpoint_required, 'Inspect wire response')
    reply = row['result']
    _require(not isinstance(reply, dict) or not (reply.get('error') or reply.get('isError')),
             'Inspect original native response was an error')
    ids.add(identifier)
    return reply


def _admission(rows, load_line, first_read_line, context, dependencies, ids, endpoint_required):
    window = [(line, row) for line, row in rows if load_line < line < first_read_line]
    begin, start = _one(window, _kind(_STARTED), 'post-load inspect dependency admission start')
    end, admitted = _one(window, _kind(_ADMITTED), 'post-load inspect dependency admission')
    scope = start.get('scenarioStep')
    _require(begin < end and json_equal(start.get('context'), context)
             and json_equal(admitted.get('context'), context)
             and json_equal(admitted.get('scenarioStep'), scope)
             and (scope is None or type(scope.get('requestAttempt')) is int and scope['requestAttempt'] == 0),
             'Inspect dependency admission does not belong to the loaded world or admission scope')
    between = [(line, row) for line, row in window if begin < line < end]
    before, guard = next((entry for entry in reversed(window)
                          if entry[0] < begin and entry[1]['kind'] == inventory_events.VALIDATED), (0, {}))
    after, end_guard = _one(between, _kind(inventory_events.VALIDATED), 'final inspect admission guard')
    _require(load_line < before < begin < after < end
             and all(_same_world(row, context) and json_equal(row.get('scenarioStep'), scope)
                     for row in (guard, end_guard)),
             'Inspect admission lacks both original world guards')
    port = context['port']
    for row in (guard, end_guard):
        _require_endpoint(row, port, endpoint_required, 'Inspect admission world guard')
    native = [(line, row) for line, row in between if _tool(row, 'inspect')]
    _require(len(native) == len(dependencies) + 1 and native[-1][0] < after
             and all(json_equal(row.get('scenarioStep'), scope) for _, row in native),
             'Inspect dependency admission lacks the original ordered registry and probe responses')
    registry_line, registry = native[0]
    registry_reply = _wire(registry, {'kind': 'extensions'}, ids, port, endpoint_required)
    providers, pins = inspect_dependencies.registry_proof(dependencies, registry_reply)
    # Config object ordering can change on serialization. Match each original
    # probe by its declared kind after the registry and before the final guard.
    probes = {}
    for kind, declaration in dependencies.items():
        line, row = _one(native[1:], lambda row: _tool(row, 'inspect', kind=kind),
                         'native dependency probe for ' + kind)
        reply = _wire(row, inspect_dependencies.probe_request(kind, declaration), ids, port, endpoint_required)
        inspect_dependencies.require_probe(kind, declaration, reply)
        probes[kind] = line
    images = admitted['modules']
    _require(type(images) is dict and set(images) == pins.keys()
             and json_equal(admitted['providers'], providers),
             'Inspect admission differs from the original schema or pinned image set')
    for name, sha in pins.items():
        require_image(name, sha, images[name])
    body = {'context': context, 'providers': providers, 'modules': images}
    return body, {'line': end, 'registryLine': registry_line, 'probeLines': probes,
                  'guards': [before, after], 'modules': images}


def _attempt_rows(scoped, kind):
    groups = defaultdict(list)
    for line, row in scoped:
        if row['kind'] in (inventory_events.VALIDATED, _OBSERVED) or _tool(row, 'inspect', kind=kind):
            groups[row['scenarioStep']['requestAttempt']].append((line, row))
    return groups


def _require_module_samples(observed, expected):
    for key in ('modulesBefore', 'modulesAfter'):
        if expected is None:
            _require(key not in observed, 'Inspect module samples lack a matching archived evidence version')
        else:
            _require(json_equal(observed.get(key), expected),
                     f'Inspect {key} does not match its admitted module image set')


def _read_attempt(entries, context, request, admission_sha, ids, endpoint_required, expected_modules):
    _require(len(entries) == 4,
             'Inspect step needs two guards, one original wire response and one accepted observation per attempt')
    (before_line, before), (line, raw), (after_line, after), (accepted, observed) = entries
    _require(before['kind'] == after['kind'] == inventory_events.VALIDATED
             and _tool(raw, 'inspect', kind=request['kind']) and observed['kind'] == _OBSERVED
             and observed.get('kindName') == request['kind']
             and observed.get('admissionSha256') == admission_sha
             and all(_same_world(row, context) for row in (before, after)),
             'Inspect observation is detached from its wire response, admission or loaded world')
    port = context['port']
    for row in (before, after):
        _require_endpoint(row, port, endpoint_required, 'Inspect readback world guard')
    checkpoint = {'transitionKey': 'ownedLoadTransition', 'game': context['game'],
                  'worldGeneration': context['worldGeneration'], 'port': context['port']}
    reply = _wire(raw, request, ids, port, endpoint_required)
    _require(json_equal(observed.get('before'), {**checkpoint, 'cursor': before['cursor']})
             and json_equal(observed.get('after'), {**checkpoint, 'cursor': after['cursor']})
             and observed.get('requestSha256') == digest(request)
             and observed.get('replySha256') == digest(reply),
             'Inspect observation does not match the original guards, wire or reply')
    _require_module_samples(observed, expected_modules)
    return reply, observed['after'], {'line': accepted, 'responseLine': line, 'guards': [before_line, after_line],
                                      'clientRequestId': raw['clientRequestId']}


def verify_readback(directory, state, rows, scoped, slot, load, dependencies):
    dependencies = inspect_dependencies.policy(inspect_dependencies.bound(state, dependencies))
    endpoint_required = archived_evidence_marker(
        directory, state, 'inspect_dependencies.py', 'inspectDependencyEndpointEvidenceVersion',
        'INSPECT_ENDPOINT_EVIDENCE', inspect_dependencies.INSPECT_ENDPOINT_EVIDENCE,
    )
    module_required = archived_evidence_marker(
        directory, state, 'inspect_dependencies.py', 'inspectDependencyModuleEvidenceVersion',
        'INSPECT_MODULE_EVIDENCE', inspect_dependencies.INSPECT_MODULE_EVIDENCE,
    )
    _require(endpoint_required or not module_required,
             'Inspect module samples require archived DevBench endpoint evidence')
    request = slot['declared']['args']
    kind = request['kind']
    context = {'game': load['afterWorld']['game'], 'port': load['afterWorld']['port'],
               'worldGeneration': load['worldGeneration'], 'policySha256': digest(dependencies)}
    attempts = _attempt_rows(scoped, kind)
    final = slot['proof']['requestAttempts']
    _require(len(attempts) == final and all(index in attempts for index in range(1, final + 1)),
             'Inspect journal does not corroborate all declared readback attempts')
    ids = set()
    admission, proof = _admission(rows, load['completedLine'], attempts[1][0][0], context,
                                  dependencies, ids, endpoint_required)
    _require(inspect_extension._matches(admission['providers'][kind]['inputSchema'], request),
             'Selected static inspect request does not match the admitted input schema')
    expected_modules = None
    if module_required:
        names = sorted(name.casefold() for name in dependencies[kind]['modules'])
        expected_modules = {name: admission['modules'][name] for name in names}
    admission_sha = digest(admission)
    answers = []
    for index in range(1, final + 1):
        reply, last_checkpoint, attempt = _read_attempt(attempts[index], context, request, admission_sha, ids,
                                                        endpoint_required, expected_modules)
        _require((first_step_failure(reply, slot['declared']) is None) == (index == final),
                 'Original replies do not corroborate when the readback assertions passed')
        answers.append(attempt)
    _require(json_equal(reply, slot['raw']), 'Original readback reply differs from the selected step receipt')
    end_guard, ordinal = _checkpoint(rows, scoped, answers[-1]['line'], last_checkpoint, state)
    _require(ordinal == load['ordinal'] and end_guard == answers[-1]['guards'][-1],
             'Selected inspect reading no longer belongs to the requested load')
    endpoint = {'status': 'verified', 'port': context['port']} if endpoint_required else {'status': 'legacy-unrecorded'}
    modules = ({'status': 'verified', 'basis': 'matching samples before and after each wire reply',
                'moduleNames': list(expected_modules)}
               if module_required else {'status': 'legacy-unrecorded'})
    return {'kind': kind, 'worldGeneration': context['worldGeneration'], 'loadOrdinal': ordinal,
            'receipt': slot['proof'], 'admission': proof, 'attempts': answers, 'devbenchEndpoint': endpoint,
            'moduleContinuity': modules}
