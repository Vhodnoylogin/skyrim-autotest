"""Corroborate an effectWitness from saved steps, original tool rows and guards."""

import argparse
import hashlib
import json
import ntpath
from pathlib import Path
import re

from . import actor_domain, effect_witness, inspect_extension, inspect_series, interactive_bindings
from . import inventory_events, producer_timing, qualification_modules, test_extension
from .native_session import settings
from .owned_saves import lifecycle
from .qualification_run import _archived_source_proof, _entries, _PROOF_ERRORS, _require, _RUN_ID
from .qualification_steps import _artifact, _decode, _JOURNAL_LIMIT, _JSON_LIMIT, _read_json, read_step_receipt
from .restart_budget import digest
from .scenarios import json_equal, validate


_MAX_WINDOW = 96 * 1024**2
_BASE_CONTEXT = ('runId', 'scenarioSha256', 'phase', 'gameEdition', 'game', 'worldGeneration', 'step', 'manifestSha256')


def _one(rows, match, description):
    found = [entry for entry in rows if match(entry[1])]
    _require(len(found) == 1, 'Effect archive requires one original ' + description)
    return found[0]


def _kind(kind):
    return lambda row: row['kind'] == kind


def _tool(row, name, **args):
    return (row['kind'] == 'tool' and row.get('tool') == name and
            all(json_equal(row['args'].get(key), value) for key, value in args.items()))


def _plan(directory, state, scenario):
    archived = state['testExtensionPlan']
    used = {record['manifestSha256'] for record in archived.values()}
    pins = []
    for input_pin in state['configuration']['test_extensions']:
        sha = input_pin['sha256']
        if sha not in used:
            continue
        _require(type(sha) is str and test_extension.SHA256.fullmatch(sha), 'Invalid archived extension manifest pin')
        path = directory / 'test-extensions' / (sha + '.json')
        _entries(path)
        pins.append({'path': str(path), 'sha256': sha})
    _require({pin['sha256'] for pin in pins} == used, 'Archived plan lacks its configured manifest pins')
    cfg = {**state['configuration'], 'test_extensions': pins}
    rebuilt, _ = test_extension.prepare(cfg, scenario)
    _require(digest(rebuilt) == digest(archived) == state['testExtensionPlanSha256'],
             'Frozen extension plan does not match the archived scenario and manifests')
    return rebuilt


def _slots(directory, scenario, section, index, run_id):
    slots = []
    for i in range(index - 2, index + 1):
        paths = list(directory.glob(f'scenario-step-{section}-{i:03d}-*.receipt.json'))
        _require(len(paths) == 1, f'Effect archive needs one original receipt for {section}:{i}')
        slot = read_step_receipt(directory, paths[0], section, i, scenario[section][i], run_id, response_limit=_MAX_WINDOW)
        _require(slot['proof']['requestAttempts'] == 1, 'Effect receipt did not use one declared attempt')
        slots.append(slot)
    _require(slots[0]['finished'] <= slots[1]['started'] and slots[1]['finished'] <= slots[2]['started']
             and len({s['proof']['receiptId'] for s in slots}) == 3,
             'Effect receipt timing or identity does not follow the declared order')
    return slots


def _journal(path, slots, provider, binding):
    by_id = {s['proof']['receiptId']: i for i, s in enumerate(slots)}
    selected = {(s['proof']['step']['section'], s['proof']['step']['index']) for s in slots}
    groups = [[], [], []]
    guards, invocations, probe_history = [], [], []
    ordinary_guard = None
    registry = caps = admission = None
    rank, started, finished, consumed, retained = -1, False, False, 0, 0
    journal_hash = hashlib.sha256()
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for line_number, raw in enumerate(iter(lambda: stream.readline(_JSON_LIMIT + 1), b''), 1):
            consumed += len(raw)
            _require(len(raw) <= _JSON_LIMIT and consumed <= _JOURNAL_LIMIT and raw.endswith(b'\n'),
                     'Effect archive journal is oversized or truncated')
            journal_hash.update(raw)
            row = _decode(raw)
            _require(type(row) is dict and type(row.get('kind')) is str, 'Malformed effect archive journal row')
            scope = row.get('scenarioStep', {})
            current = by_id.get(scope.get('receiptId'))
            if current is None:
                _require((scope.get('section'), scope.get('index')) not in selected,
                         'Effect journal substitutes a different receipt in a declared step')
            if not started:
                if _tool(row, 'inspect') and row['args'] == {'kind': 'extensions'}:
                    registry = (line_number, row)
                elif _tool(row, 'inspect', kind=provider, action='capabilities'):
                    caps = (line_number, row)
                elif row['kind'] == 'test-extension-admitted':
                    admission = registry, caps, (line_number, row)
                    registry = caps = None
            if current is not None:
                proof = slots[current]['proof']
                attempt = scope.get('requestAttempt')
                expected = {'receiptId': proof['receiptId'], 'section': proof['step']['section'],
                            'index': proof['step']['index'], 'requestAttempt': attempt}
                _require(not finished and current >= rank and type(attempt) is int and attempt in (0, 1)
                         and (not groups[current] or attempt == 1 or groups[current][-1][1]['scenarioStep']['requestAttempt'] == 0)
                         and json_equal(scope, expected), 'Effect journal receipt scope or attempt order changed')
                rank = current
                groups[current].append((line_number, row))
            if current == 0 and row['kind'] == 'test-extension-intent':
                started = True
            kind = row['kind']
            if not started and kind == inventory_events.VALIDATED and 'probeBinding' not in row:
                ordinary_guard = (line_number, row)
            if not started and kind == 'probe-reference-prepared':
                probe_history = [ordinary_guard] if ordinary_guard is not None else []
                probe_history.append((line_number, row))
                retained = 0
            elif probe_history and not finished and (kind in (
                    inventory_events.ENVELOPE, inventory_events.VALIDATED,
                    'probe-reference-bind-intent', 'probe-reference-invalidated')
                    or _tool(row, 'papyrus', script='ObjectReference', action='call')
                    and row['args'].get('function') in ('PlaceAtMe', 'DropObject')):
                probe_history.append((line_number, row))
                if rank < 0:
                    retained += len(raw)
                    _require(retained <= _MAX_WINDOW, 'Effect archive probe binding exceeds the evidence bound')
            if rank >= 0 and not finished and row['kind'] in (inventory_events.ENVELOPE, inventory_events.VALIDATED):
                guards.append((line_number, row))
            if (started and not finished and row['kind'] in ('tool', 'tool-error') and row.get('tool') == 'papyrus'
                    and row['args'].get('action') == 'call' and row['args'].get('script') == binding['script']
                    and row['args'].get('function') == binding['function']):
                invocations.append((line_number, row))
            if started and not finished and row['kind'] == 'test-extension-admitted':
                raise ValueError('Extension admission changed inside the effect interval')
            if current is not None or rank >= 0 and not finished:
                retained += len(raw)
                _require(retained <= _MAX_WINDOW, 'Effect archive window exceeds the evidence bound')
            if current == 2 and row['kind'] == 'test-extension-returned':
                finished = True
    return groups, guards, probe_history, admission, invocations, journal_hash.hexdigest()


def _wrapper(slot, rows, record, world, role):
    raw = slot['raw']
    identity = {key: record[key] for key in ('extension', 'version', 'operation', 'abiVersion')}
    evidence = raw['evidence']
    proof = evidence[effect_witness.FIELD]
    expected = {**world, 'step': record['step'], 'manifestSha256': record['manifestSha256']}
    _require(set(raw) == {'extension', 'result', 'evidence'} and json_equal(raw['extension'], identity)
             and all(json_equal(evidence.get(key), value) for key, value in expected.items())
             and proof.get('schemaVersion') == 1 and proof.get('role') == role
             and proof.get('receiptId') == slot['proof']['receiptId'],
             'Effect response wrapper differs from the declared step, scope or observed world')
    intent_line, intent = _one(rows, _kind('test-extension-intent'), 'effect step intent')
    returned_line, returned = _one(rows, _kind('test-extension-returned'), 'effect step return')
    markers = ('test-extension-intent', 'test-extension-returned', 'test-extension-series-sample',
               'interactive-binding-qualified', 'interactive-binding-invocation', 'platform-actor-observation')
    measured = {'value', 'afterValue', 'delta'}
    if role == 'readback' and producer_timing.FIELD in record[effect_witness.FIELD]['spec']:
        measured.add(producer_timing.FIELD)
    intent_proof = {key: value for key, value in proof.items() if key not in measured}
    _require(intent_line < returned_line and json_equal(returned.get('evidence'), evidence)
             and json_equal(returned.get('extension'), identity) and json_equal(intent.get('extension'), identity)
             and all(json_equal(intent['evidence'].get(key), evidence[key]) for key in _BASE_CONTEXT)
             and json_equal(intent['evidence'][effect_witness.FIELD], intent_proof)
             and all(row['scenarioStep']['requestAttempt'] == 1 for _, row in rows if row['kind'] in markers),
             'Effect receipt and original intent/return do not match')
    native_rows = [row for line, row in rows
                   if intent_line < line < returned_line and row['kind'] in ('tool', 'tool-error')]
    _require_endpoint((evidence, intent['evidence'], *native_rows), world, 'Effect receipt or native call')
    _require(all(row['kind'] == 'tool' for row in native_rows), 'Effect step contains a failed native call')
    images = evidence.get('requiredModuleImages')
    if record['export'].get('requiredModules'):
        _require(type(images) is dict and set(images) == {'before', 'after'}
                 and json_equal(images['before'], images['after'])
                 and json_equal(intent['evidence'].get('requiredModuleImages'), {'before': images['before']}),
                 'Effect required module images differ across intent and return')
    else:
        _require('requiredModuleImages' not in evidence and 'requiredModuleImages' not in intent['evidence'],
                 'Effect receipt includes undeclared required module images')
    return proof, intent_line, returned_line


def _require_endpoint(rows, world, description):
    if 'port' in world:
        _require(all(json_equal(row.get('port'), world['port']) for row in rows),
                 description + ' uses a different or missing DevBench endpoint')
    else:
        _require(not any('port' in row for row in rows),
                 description + ' contains endpoint evidence from an undeclared format')


def _admit(admission_rows, export, state, world, before_line, required_capabilities):
    _require(admission_rows is not None and all(admission_rows),
             'Effect archive lacks original registry, capabilities or provider admission')
    registry, caps, recorded = admission_rows
    line, row = recorded
    provider, game = export['provider'], world['game']
    _require(registry[0] < caps[0] < line < before_line and json_equal(row.get('game'), game)
             and json_equal(row.get('worldGeneration'), world['worldGeneration'])
             and row['planSha256'] == state['testExtensionPlanSha256'],
             'Effect provider admission is outside the scoped world or plan')
    _require_endpoint((registry[1], caps[1], row), world, 'Effect provider admission')
    inspect_extension.require_registration(registry[1]['result'], provider, export['inputSchema'])
    capabilities = caps[1]['result']
    session, epoch = inspect_extension.require_capabilities(export, capabilities, game, [{}])
    image_pin = export['providerModule']
    original = row['observations'][provider]
    image = original['module']
    qualification_modules.require_image(image_pin['basename'].casefold(), image_pin['sha256'], image)
    expected = {'module': image, 'session': session, 'epoch': epoch,
                'inputSchemaSha256': digest(export['inputSchema'])}
    if 'initialWorld' in capabilities:
        expected['initialWorld'] = inspect_extension.require_initial_vr_evidence(
            state, export, game, world['worldGeneration'], epoch, capabilities)
    if required_capabilities:
        _require(all(json_equal(capabilities.get(key), value) for key, value in required_capabilities.items()),
                 'Original effect provider lacks the required timing capability')
        expected['capabilities'] = required_capabilities
    _require(json_equal(original, expected),
             'Archived effect provider admission differs from the original registry and capabilities')
    return original, line, row


def _required_modules(records, slots, admission):
    admitted = admission.get('requiredModuleImages', {})
    verified = {}
    for record, slot in zip(records, slots, strict=True):
        pins = record['export'].get('requiredModules')
        if not pins:
            continue
        images = slot['raw']['evidence']['requiredModuleImages']['before']
        _require(type(admitted) is dict and type(images) is dict and images.keys() == {pin['basename'] for pin in pins},
                 'Effect receipt lacks the declared required module images')
        for pin in pins:
            name = pin['basename']
            image = images[name]
            qualification_modules.require_image(name, pin['sha256'], image)
            _require(json_equal(image, admitted.get(name)), 'Effect required module image differs from admission: ' + name)
            verified[name] = image
    return verified


def _snapshot(row, export, wired, world, admitted, previous):
    args = row['args']
    nonce = args.get('requestNonce')
    _require(type(nonce) is str and re.fullmatch(r'[0-9a-f]{32}', nonce)
             and json_equal({k: v for k, v in args.items() if k not in ('kind', 'action', 'timeoutMs', 'requestNonce')}, wired)
             and inspect_extension._matches(export['inputSchema'], args),
             'Original snapshot request does not match the frozen actor query')
    raw = row['result']
    cursor = inspect_extension.snapshot_cursor(export, wired, raw, world['game'], world['worldGeneration'], admitted, nonce)
    inspect_extension.require_fresh_snapshot(previous, cursor)
    _require(previous is None or cursor['clock'] > previous['clock'], 'Original effect sample clock did not advance')
    return raw, cursor, nonce


def _reads(slot, rows, extent, export, admitted, world, spec, actor, previous=None, nonces=None,
           *, operation_nonce=None, series_module_evidence=False):
    _, intent, returned = extent
    sampling = slot['declared']['args'].get('sampling')
    wired = effect_witness.wire(export, slot['declared']['args']['request'], spec, actor['reference'],
                                operation_nonce=operation_nonce)
    provider = export['provider']
    native = [(line, row) for line, row in rows if _tool(row, 'inspect', kind=provider, action='snapshot')]
    native_lines = {line for line, _ in native}
    marks = [(line, row) for line, row in rows if row['kind'] == 'test-extension-series-sample']
    _require(native and all(intent < line < returned and row['scenarioStep']['requestAttempt'] == 1 for line, row in native)
             and not any(row['kind'] == 'tool' and intent < line < returned and line not in native_lines
                         for line, row in rows), 'Effect observation has missing or unrelated native calls')
    envelope = {'identifier': provider, 'version': export['providerVersion'], 'module': admitted['module'],
                'inputSchemaSha256': admitted['inputSchemaSha256']}
    result = slot['raw']['result']
    module_digest = (digest(slot['raw']['evidence']['requiredModuleImages']['before'])
                     if series_module_evidence and export.get('requiredModules') else None)
    if nonces is None:
        nonces = set()
    samples = []
    if sampling is None:
        _require(len(native) == 1 and not marks, 'Effect step needs one original single snapshot')
    else:
        _require(len(native) == len(marks) <= sampling['samples'], 'Effect series lacks one original marker per snapshot')
    for index, (line, row) in enumerate(native):
        raw, previous, nonce = _snapshot(row, export, wired, world, admitted, previous)
        _require(nonce not in nonces, 'Effect snapshot reuses a previous request nonce')
        nonces.add(nonce)
        value = effect_witness.sample_value(spec['paths'], raw, actor)
        if sampling is None:
            envelope['sample'] = previous
            _require(json_equal(raw, result), 'Effect readback result differs from the original snapshot')
            continue
        _require(not samples or 'until' not in sampling or
                 samples[-1]['comparison']['matchingStreak'] < sampling['until']['consecutiveSamples'],
                 'Effect series continued after the declared convergence')
        mark_line, mark = marks[index]
        next_line = native[index + 1][0] if index + 1 < len(native) else returned
        expected = {'sampleNumber': index + 1, 'runId': world['runId'], 'step': slot['proof']['step'],
                    'provider': provider, 'requestNonce': nonce, 'sample': previous}
        _require(line < mark_line < next_line and all(json_equal(mark.get(k), v) for k, v in expected.items()),
                 'Effect sample marker does not follow its exact native reply')
        times = ['requestedAtMonotonicNs', 'receivedAtMonotonicNs']
        sample = {'result': raw, 'sample': previous}
        sample.update(inspect_series.require_sample_module_digest(mark, module_digest))
        if 'witness' in sampling:
            predecessor = samples[-1]['witness'] if samples else None
            projected = inspect_series.project_witness(raw, predecessor, sampling['witness'])
            _require(json_equal(mark.get('witness'), projected), 'Effect sample witness differs from the native reply')
            sample['witness'] = projected
        if 'until' in sampling:
            comparison = inspect_series._compare(raw, samples, sampling['until'])
            _require(json_equal(mark.get('comparison'), comparison), 'Effect convergence comparison differs from the native reply')
            sample['comparison'] = comparison
        if 'witness' in sampling or 'until' in sampling:
            times.append('acceptedAtMonotonicNs')
        stamps = [mark.get(k) for k in times]
        _require(all(type(us) is int for us in stamps) and stamps == sorted(stamps)
                 and slot['started'] <= stamps[0] <= stamps[-1] <= slot['finished']
                 and (not samples or samples[-1][times[-1]] <= stamps[0]),
                 'Effect sample host timestamps are outside their ordered step window')
        sample.update(zip(times, stamps))
        samples.append(sample)
    if sampling is not None:
        derived = inspect_series._result(samples, True, sampling.get('until'))
        _require((len(samples) == sampling['samples'] or derived.get('convergence', {}).get('status') == 'matched')
                 and json_equal(derived, result), 'Archived effect series differs from the original observations')
    _require(json_equal(envelope, slot['raw']['evidence']['provider']),
             'Effect receipt does not preserve its original provider scope')
    return value, previous, [line for line, _ in native], nonces, raw


def _guard_read(row, actor):
    if _tool(row, 'inspect', kind='world_observer', refs=[actor['reference']]):
        return True
    if _tool(row, 'papyrus', action='call', args=[]):
        args = row['args']
        if args.get('script') == 'ActorBase':
            return args.get('function') in ('GetSex', 'GetRace', 'GetWeight') and args.get('self') == {'form': actor['base']}
        return args.get('script') == 'Actor' and args.get('function') == 'GetRace' and args.get('self') == {'form': actor['reference']}
    return False


def _mutation(slot, rows, extent, configuration, binding, actor, invocations, admitted_binding,
              *, timing=None, operation_nonce=None):
    _, intent, returned = extent
    result = slot['raw']['result']
    effect_witness.mutation_actor(result, actor)
    _require(len(invocations) == 1 and invocations[0][1]['kind'] == 'tool',
             'Effect interval contains a repeated, failed or missing native mutation')
    native_line, native = invocations[0]
    marker_line, marker = _one(rows, _kind('interactive-binding-invocation'), 'mutation invocation marker')
    qualified_line, qualified = _one(rows, _kind('interactive-binding-qualified'), 'guarded binding qualification')
    describe_line, description = _one([(line, row) for line, row in rows if intent < line < qualified_line],
                                      lambda row: _tool(row, 'papyrus', action='describe', script=binding['script']),
                                      'binding metadata read')
    metadata = interactive_bindings.validate_metadata(binding, description['result'])
    _require(json_equal(metadata, qualified.get('metadata')) and json_equal(metadata, admitted_binding)
             and qualified.get('bindingId') == marker.get('bindingId') == result.get('bindingId') == binding['id']
             and intent < describe_line < qualified_line < native_line < marker_line < returned
             and native.get('scenarioStep') == marker['scenarioStep'],
             'Native mutation is outside its admitted metadata, role or journal order')
    policy = settings(configuration)['nativeBindings']
    target = {key: actor[key] for key in ('reference', 'base')}
    request = test_extension._binding_request(binding, slot['declared']['args']['request'], policy, lambda _: target,
                                              timing=timing, operation_nonce=operation_nonce)
    args = []
    for index, value in enumerate(request['args']):
        if index in binding['actorArgs']:
            args.append({'form': value['reference']})
        elif index in binding['raceArgs']:
            args.append({'form': value})
        else:
            args.append(value)
    wire = {'action': 'call', 'script': binding['script'], 'function': binding['function'], 'args': args}
    if binding['actorSelf']:
        wire['self'] = {'form': target['reference']}
    timeout = native['args'].get('timeoutMs')
    response = native['result']
    invocation = {'requestSha256': digest(native['args']), 'responseSha256': digest(response)}
    _require(type(timeout) is int and 1 <= timeout <= 6000
             and json_equal(native['args'], {**wire, 'timeoutMs': timeout})
             and response.get('called') is True and str(response.get('returnedType', '')).casefold() == binding['returnType']
             and result.get('returnedType') == binding['returnType']
             and json_equal(interactive_bindings._value(response['returned'], binding['returnType'], returned=True), result['returned'])
             and json_equal(invocation, result['invocation'])
             and all(marker.get(k) == value for k, value in invocation.items()),
             'Native callback differs from the frozen typed mutation, target or original hashes')
    if timing is not None:
        producer_timing.require_acceptance(result)
    allowed = {describe_line, native_line}
    _require(all(row['kind'] != 'tool' or not intent < line < returned or line in allowed or _guard_read(row, actor)
                 for line, row in rows), 'Effect mutation contains an unrelated tool call')
    observations = [(line, row) for line, row in rows if intent < line < returned and row['kind'] == 'platform-actor-observation']
    _require(len(observations) == 3 and describe_line < observations[0][0] < qualified_line < observations[1][0]
             < native_line < marker_line < observations[2][0], 'Missing original actor guards around the mutation')
    prior = describe_line
    for line, observation in observations:
        originals = [row['result'] for observed_line, row in rows
                     if prior < observed_line < line and _tool(row, 'inspect', kind='world_observer', refs=[target['reference']])]
        _require(len(originals) == 2 and json_equal(actor['incarnation'], observation['incarnation'])
                 and observation['actor'].get('loaded3D') is True
                 and all(observation['actor'].get(k) == value for k, value in target.items()),
                 'Mutation actor guard differs from the declared fixture')
        for native_read in originals:
            incarnation, observed, _ = actor_domain.anchor_result(native_read, target['reference'])
            _require(json_equal(incarnation, actor['incarnation']) and actor_domain.form(observed.get('baseForm')) == target['base']
                     and observed.get('loaded3D') is True, 'Native actor guard did not observe the same loaded actor')
        prior = line
    _require(json_equal(qualified.get('actors'), [{'actor': observations[0][1]['actor'], 'incarnation': actor['incarnation']}])
             and json_equal(result['actors'], [{'actor': observations[2][1]['actor'], 'incarnation': actor['incarnation']}]),
             'Binding activation or return omitted the original observed actor')
    return {'nativeLine': native_line, 'invocationLine': marker_line, 'actorGuardLines': [line for line, _ in observations]}


def _probe_origin(history, begin, end, world):
    binding = begin[1]['probeBinding']
    wanted = {'game': world['game'], 'worldGeneration': world['worldGeneration'],
              'transitionKey': binding['transitionKey']}
    _require(all(json_equal(binding.get(k), v) for k, v in wanted.items())
             and type(binding.get('bindingId')) is str and re.fullmatch(r'[0-9a-f]{32}', binding['bindingId'])
             and type(binding.get('creationCursor')) is int and binding['creationCursor'] >= 0,
             'Effect probe binding is outside the original world')
    created_line, creation = _one(history, _kind('probe-reference-prepared'), 'probe creation checkpoint')
    bind_line, intent = _one(history, _kind('probe-reference-bind-intent'), 'probe binding intent')
    origin = history[0]
    prep = {key: value for key, value in binding.items() if key != 'reference'}
    _require(origin[1]['kind'] == inventory_events.VALIDATED and 'probeBinding' not in origin[1]
             and origin[1].get('cursor') == binding['creationCursor'] and json_equal(origin[1].get('game'), world['game'])
             and origin[1].get('generation') == world['worldGeneration']
             and origin[1].get('basis') == binding['transitionKey'] + ' and contiguous native lifecycle; old probe remains invalid'
             and origin[0] < created_line < bind_line < begin[0]
             and creation.get('runId') == intent.get('runId') == world['runId']
             and json_equal(creation.get('preparation'), prep) and json_equal(intent.get('probeBinding'), binding),
             'Effect probe creation is missing its original world cursor handoff')
    native_line, spawned = _one([(line, row) for line, row in history if created_line < line < bind_line],
                                lambda row: _tool(row, 'papyrus', script='ObjectReference', action='call')
                                and row['args'].get('function') in ('PlaceAtMe', 'DropObject'),
                                'native probe creation')
    _require(spawned['result'].get('called') is True and spawned['result']['returned']['formId'] == binding['reference'],
             'Effect probe binding does not name the originally created reference')
    _require(not any(row['kind'] == 'probe-reference-invalidated' for line, row in history if bind_line < line <= end[0]),
             'Probe reference was invalidated inside the effect interval')
    first_bound = next((line for line, row in history if bind_line < line < begin[0]
                        and row['kind'] == inventory_events.VALIDATED and json_equal(row.get('probeBinding'), binding)), None)
    _require(first_bound is not None, 'Missing successful original probe binding guard before the baseline')
    return origin, {'bindingId': binding['bindingId'], 'reference': binding['reference'], 'creationLine': native_line,
                    'preparedLine': created_line, 'bindingIntentLine': bind_line, 'firstBoundGuardLine': first_bound}


def _lifecycle(rows, before_line, after_line, returned, world, slots, probe_history):
    guards = [item for item in rows if item[1]['kind'] == inventory_events.VALIDATED]

    def witness(item, slot):
        context = item[1].get('scenarioStep', {})
        return context.get('receiptId') == slot['proof']['receiptId'] and context.get('requestAttempt') == 1

    begin = next((item for item in reversed(guards) if item[0] < before_line and witness(item, slots[0])), None)
    end = next((item for item in guards if after_line < item[0] < returned and witness(item, slots[-1])), None)
    if begin is None or end is None:
        raise ValueError('Missing original world guards around the full effect interval')
    anchor = begin[1]
    basis = anchor.get('basis', '')
    key, sep, _ = basis.partition(' and contiguous native lifecycle;')
    _require(sep and key in ('initialWorldTransition', 'probeFixtureTransition', 'ownedLoadTransition')
             and json_equal(anchor.get('game'), world['game'])
             and json_equal(anchor.get('generation'), world['worldGeneration']),
             'Effect interval is outside the declared guard authority or observed world')
    binding = anchor.get('probeBinding')
    if binding is not None:
        _require(basis.endswith('; probe reference bound') and binding.get('transitionKey') == key,
                 'Effect probe binding lacks its declared guard authority')
        origin, probe = _probe_origin(probe_history, begin, end, world)
        rows = probe_history
    else:
        _require(basis.endswith('; old probe remains invalid'), 'Unrecognized ordinary effect world guard')
        origin, probe = begin, None
    port = world.get('port', anchor.get('port'))
    if port is not None or 'port' in anchor:
        _require(type(port) is int and 1 <= port <= 65535 and json_equal(anchor.get('port'), port)
                 and json_equal(origin[1].get('port'), port),
                 'Effect lifecycle origin uses a different or missing DevBench endpoint')
    window = []
    ordinals = None
    for line, row in rows:
        if not origin[0] < line <= end[0] or row['kind'] not in (inventory_events.ENVELOPE, inventory_events.VALIDATED):
            continue
        if row['kind'] == inventory_events.VALIDATED:
            _require(row.get('basis') == basis, 'Guard authority changed inside the effect interval')
        elif row.get('transitionKey') != key:
            _require('transitionKey' not in row, 'Conflicting world transition stream inside the effect interval')
            continue
        else:
            current = row.get('loadOrdinal'), row.get('restartOrdinal')
            if ordinals is None:
                ordinals = current
            _require(current == ordinals and row.get('runId') == world['runId'],
                     'Effect lifecycle envelope belongs to a different run or load/restart')
        _require(json_equal(row.get('probeBinding'), binding), 'Probe binding changed inside the effect event stream')
        if port is not None:
            _require(json_equal(row.get('port'), port),
                     'DevBench endpoint changed or was missing inside the original effect interval')
        window.append((line, row))
    _, finish, events = inventory_events._window(window, origin, end)
    names = [lifecycle(event) for event in events if event['topic'] == 'lifecycle']
    _require(all(type(name) is str and name for name in names), 'Malformed lifecycle event inside the effect interval')
    _require(not set(names).intersection(('newGame', 'preLoadGame', 'postLoadGame')),
             'A New Game or load crossed the original effect interval')
    if binding is not None:
        _require(not any(event['topic'] == 'scene.cellLoaded' for event in events),
                 'A player cell change crossed the bound probe interval')
    start = anchor['cursor']
    transitions = [event for event in events if event['topic'] in ('menu', 'scene.cellLoaded')]
    _require(all(type(event.get('data')) is dict and type(event['data'].get('name')) is str
                 and type(event['data'].get('opening')) is bool for event in transitions if event['topic'] == 'menu'),
             'Malformed menu transition inside the effect interval')
    result = {'status': 'observed-stream', 'beforeGuardLine': begin[0], 'afterGuardLine': end[0],
              'cursorBefore': start, 'cursorAfter': finish, 'transitionKey': key,
              'transitions': [event for event in transitions if event['seq'] > start], 'continuousPauseProven': False}
    if probe is not None:
        result['probeBinding'] = {**probe, 'creationCursor': origin[1]['cursor'], 'originGuardLine': origin[0]}
    return result


def verify(directory, section, index):
    output = {'schemaVersion': 1, 'scope': 'actor-effect-receipts', 'status': 'unverified'}
    try:
        directory = Path(directory).absolute()
        _entries(directory, directory=True)
        state, _ = _read_json(directory / 'state.json', _MAX_WINDOW)
        scenario, scenario_hash = _read_json(directory / 'scenario.json')
        run_id = state['id']
        _require(type(run_id) is str and _RUN_ID.fullmatch(run_id) and state.get('done') is True
                 and state.get('scenarioHash') == scenario_hash and json_equal(state.get('scenario'), scenario),
                 'Effect archive lacks a finalized run with the original scenario')
        validate(scenario, state.get('configuration'))
        _require(section in ('steps', 'postSteps') and type(index) is int and 2 <= index < len(scenario.get(section, ()))
                 and effect_witness.FIELD in scenario[section][index]['args'], 'Select a declared effectWitness readback step')
        output.update(runId=run_id, scenarioSha256=scenario_hash, section=section, index=index)
        output['executorSource'] = _archived_source_proof(directory, state['executorHashes'])
        endpoint_required = test_extension.archive_endpoint_evidence(directory, state)
        series_module_evidence = test_extension.archive_series_module_evidence(directory, state)
        plan = _plan(directory, state, scenario)
        records = [plan[f'{section}:{i}'] for i in range(index - 2, index + 1)]
        slots = _slots(directory, scenario, section, index, run_id)
        export = records[0]['export']
        binding = records[1]['export']['binding']
        groups, guards, probe_history, admission, invocations, sha = _journal(directory / 'steps.jsonl', slots, export['provider'], binding)
        base = slots[0]['raw']['evidence']
        world = {'runId': run_id, 'scenarioSha256': scenario_hash, 'gameEdition': base['gameEdition'],
                 'game': base['game'], 'worldGeneration': base['worldGeneration']}
        if endpoint_required:
            port = base.get('port')
            _require(type(port) is int and 1 <= port <= 65535, 'Effect archive lacks the exact DevBench endpoint')
            world['port'] = port
        edition = world['gameEdition']
        _require(edition in ('se', 'vr') and edition == state['configuration']['game_edition'] == state['gameEdition']
                 and qualification_modules._valid_game(world['game'])
                 and ntpath.basename(world['game']['path']).casefold() == ('skyrimse.exe' if edition == 'se' else 'skyrimvr.exe')
                 and type(world['worldGeneration']) is int and world['worldGeneration'] > 0,
                 'Effect archive lacks an exact owned game process and world identity')
        extents = [_wrapper(slot, group, record, world, role) for slot, group, record, role in
                   zip(slots, groups, records, ('baseline', 'mutation', 'readback'), strict=True)]
        _require(extents[0][2] < extents[1][1] and extents[1][2] < extents[2][1], 'Effect journal steps overlap')
        proofs = [extent[0] for extent in extents]
        actor = proofs[0]['actor']
        spec = records[2][effect_witness.FIELD]['spec']
        _require(spec['fixtureTag'] == actor['tag'] and re.fullmatch(r'[0-9a-f]{32}', actor['creationId'])
                 and actor_domain.form(actor['reference']) == actor['reference'] and actor['reference'].startswith('0xFF')
                 and actor_domain.form(actor['base']) == actor['base']
                 and all(json_equal(proof['actor'], actor) for proof in proofs),
                 'Effect witness actor changed across the three receipts')
        timing = spec.get(producer_timing.FIELD)
        operation_nonce = slots[1]['proof']['receiptId'] if timing is not None else None
        if timing is not None:
            _require(endpoint_required, 'Producer timing archive lacks the exact DevBench endpoint')
            _require({'producer_timing.py', 'effect_witness.py', 'test_extension.py', 'inspect_extension.py',
                      'interactive_bindings.py', 'effect_archive.py'} <= state['executorHashes'].keys(),
                     'Producer timing archive lacks the original executor source pins')
        capabilities = producer_timing.required_capabilities(plan, export['provider'])
        admitted, admission_line, admitted_plan = _admit(admission, export, state, world, extents[0][1], capabilities)
        required_images = _required_modules(records, slots, admitted_plan)
        before, cursor, native_before, nonces, _ = _reads(slots[0], groups[0], extents[0], export, admitted, world, spec, actor)
        mutation = _mutation(slots[1], groups[1], extents[1], state['configuration'], binding, actor,
                             invocations, admitted_plan['bindings'][binding['id']],
                             timing=timing, operation_nonce=operation_nonce)
        after, final_cursor, native_after, _, final_raw = _reads(slots[2], groups[2], extents[2], export, admitted,
                                                                world, spec, actor, cursor, nonces,
                                                                operation_nonce=operation_nonce,
                                                                series_module_evidence=series_module_evidence)
        before_link, mutation_link = (effect_witness._link(slot) for slot in slots[:2])
        expected = {'schemaVersion': 1, 'actor': actor, 'receiptId': slots[0]['proof']['receiptId'], 'role': 'baseline', 'value': before}
        middle = {**expected, 'receiptId': slots[1]['proof']['receiptId'], 'role': 'mutation'}
        del middle['value']
        middle.update(baseline=before_link, beforeValue=before)
        if operation_nonce is not None:
            middle['operationNonce'] = operation_nonce
        final = {**middle, 'receiptId': slots[2]['proof']['receiptId'], 'role': 'readback', 'mutation': mutation_link}
        effect_witness.after_value(final, after)
        if timing is not None:
            final[producer_timing.FIELD] = producer_timing.verify(timing, final_raw, actor, operation_nonce,
                                                                cursor, final_cursor)
        _require(all(json_equal(a, b) for a, b in zip(proofs, (expected, middle, final), strict=True)),
                 'Effect witness values or receipt pins differ from original observations')
        output.update(journalSha256=sha, observations='verified', admissionLine=admission_line, mutation=mutation,
                      baselineNativeLine=native_before[0], readbackNativeLines=native_after,
                      readbackReceipt=effect_witness._link(slots[2]), effectWitness=final)
        if required_images:
            output['requiredModuleImages'] = required_images
        try:
            output['lifecycle'] = _lifecycle(guards, native_before[0], native_after[-1], extents[2][2], world, slots, probe_history)
        except ValueError as error:
            output['lifecycle'] = {'status': 'unverified', 'reason': str(error), 'continuousPauseProven': False}
            raise
        output['devbenchEndpoint'] = ({'status': 'verified', 'port': world['port']} if endpoint_required
                                     else {'status': 'legacy-unrecorded'})
        output['status'] = 'verified'
    except _PROOF_ERRORS as error:
        output['reason'] = str(error)
    return output


def main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-effect')
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--section', choices=('steps', 'postSteps'), default='steps')
    parser.add_argument('--index', type=int, required=True, help='Zero-based effectWitness readback step index')
    options = parser.parse_args(args)
    result = verify(options.run_directory, options.section, options.index)
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'verified' else 2
