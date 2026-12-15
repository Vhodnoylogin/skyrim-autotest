"""Reconstruct one standalone inspect series from its archived native evidence."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import ntpath
from pathlib import Path

from . import effect_archive, effect_witness, inspect_extension, inspect_series, inventory_events
from . import producer_timing, qualification_modules, test_extension
from .qualification_run import _archived_source_proof, _entries, _PROOF_ERRORS, _require, _RUN_ID
from .qualification_steps import _artifact, _decode, _JOURNAL_LIMIT, _JSON_LIMIT, _read_json, read_step_receipt
from .restart_budget import digest
from .scenarios import json_equal, validate


_MAX_WINDOW = 96 * 1024**2
_INTENT = 'test-extension-intent'
_RETURN = 'test-extension-returned'
_MARK = 'test-extension-series-sample'
_GUARD = inventory_events.VALIDATED
_EVENT_KINDS = (inventory_events.ENVELOPE, _GUARD)


def _journal(path, slot, provider, expected_nonces):
    identifier, step = (slot['proof'][key] for key in ('receiptId', 'step'))
    location = step['section'], step['index']
    scoped, guards, probe_history = [], [], []
    registry = caps = admission = ordinary_guard = None
    opened = closed = False
    last_attempt = retained = consumed = 0
    nonce_counts = Counter()
    checksum = sha256()
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for line_number, raw in enumerate(iter(lambda: stream.readline(_JSON_LIMIT + 1), b''), 1):
            consumed += len(raw)
            _require(len(raw) <= _JSON_LIMIT and consumed <= _JOURNAL_LIMIT and raw.endswith(b'\n'),
                     'Snapshot series journal is oversized or truncated')
            checksum.update(raw)
            row = _decode(raw)
            _require(type(row) is dict and type(row.get('kind')) is str, 'Malformed snapshot series journal row')
            kind, scope = row['kind'], row.get('scenarioStep', {})
            _require(type(scope) is dict, 'Malformed snapshot series journal scope')
            entry = line_number, row
            selected = scope.get('receiptId') == identifier
            if selected or (scope.get('section'), scope.get('index')) == location:
                attempt = scope.get('requestAttempt')
                expected = {'receiptId': identifier, 'section': location[0], 'index': location[1],
                            'requestAttempt': attempt}
                _require(selected and not closed and type(attempt) is int and last_attempt <= attempt <= 1
                         and json_equal(scope, expected), 'Snapshot series journal changes its original receipt scope')
                last_attempt = attempt
                scoped.append(entry)
                retained += len(raw)
            if effect_archive._tool(row, 'inspect', kind=provider, action='snapshot'):
                nonce = row['args'].get('requestNonce')
                if type(nonce) is str and nonce in expected_nonces:
                    nonce_counts[nonce] += 1
            if not opened:
                if effect_archive._tool(row, 'inspect') and row['args'] == {'kind': 'extensions'}:
                    registry, caps = entry, None
                elif effect_archive._tool(row, 'inspect', kind=provider, action='capabilities'):
                    caps = entry
                elif kind == 'test-extension-admitted':
                    admission = registry, caps, entry
                    registry = caps = None
                elif kind == _GUARD and 'probeBinding' not in row:
                    ordinary_guard = entry
                elif kind == 'probe-reference-prepared':
                    probe_history = [ordinary_guard, entry] if ordinary_guard else [entry]
            if kind in _EVENT_KINDS and selected:
                guards.append(entry)
            if probe_history and not closed and (kind in (*_EVENT_KINDS, 'probe-reference-bind-intent',
                                                           'probe-reference-invalidated')
                    or (effect_archive._tool(row, 'papyrus', script='ObjectReference', action='call')
                        and row['args'].get('function') in ('PlaceAtMe', 'DropObject'))):
                probe_history.append(entry)
                retained += len(raw)
            if kind == 'test-extension-admitted' and opened and not closed:
                raise ValueError('Extension admission changed inside the snapshot series')
            if opened and not closed and not selected and kind in ('tool', 'tool-error', *_EVENT_KINDS):
                raise ValueError('Snapshot series contains an unscoped native call or world guard')
            if selected and kind == _INTENT:
                opened = True
            if selected and kind == _RETURN:
                closed = True
            _require(retained <= _MAX_WINDOW, 'Snapshot series journal evidence exceeds the retained bound')
    _require(all(nonce_counts.get(nonce) == 1 for nonce in expected_nonces),
             'Snapshot series invocation nonce is missing or repeated in the original journal')
    return scoped, guards, probe_history, admission, checksum.hexdigest()


def _wrapper(slot, rows, record, world):
    raw, evidence = slot['raw'], slot['raw']['evidence']
    identity = {key: record[key] for key in ('extension', 'version', 'operation', 'abiVersion')}
    context = {**world, 'step': record['step'], 'manifestSha256': record['manifestSha256'],
               'phase': 'scenario: ' + slot['declared']['name']}
    intent_line, intent = effect_archive._one(rows, effect_archive._kind(_INTENT), 'snapshot-series intent')
    returned_line, returned = effect_archive._one(rows, effect_archive._kind(_RETURN), 'snapshot-series return')
    _require(set(raw) == {'extension', 'result', 'evidence'} and json_equal(raw['extension'], identity)
             and json_equal(intent.get('extension'), identity) and json_equal(returned.get('extension'), identity)
             and json_equal(returned.get('evidence'), evidence) and intent_line < returned_line
             and all(json_equal(wire.get(key), value) for wire in (intent['evidence'], evidence)
                     for key, value in context.items())
             and type(evidence.get('elapsedMs')) is int and evidence['elapsedMs'] >= 0
             and all(row['scenarioStep']['requestAttempt'] == 1 for _, row in rows
                     if row['kind'] in (_INTENT, _RETURN, _MARK)),
             'Snapshot series response wrapper differs from the original step, intent or return')
    images = evidence.get('requiredModuleImages')
    if record['export'].get('requiredModules'):
        _require(type(images) is dict and set(images) == {'before', 'after'}
                 and json_equal(images['before'], images['after'])
                 and json_equal(intent['evidence'].get('requiredModuleImages'), {'before': images['before']}),
                 'Snapshot series required module images differ across intent and return')
    else:
        _require('requiredModuleImages' not in evidence and 'requiredModuleImages' not in intent['evidence'],
                 'Snapshot series includes undeclared required module images')
    return intent_line, returned_line


def _rows(slot, rows, guards, extent, export, admitted, world, module_digest, sampling):
    intent_line, returned_line = extent
    native = [(line, row) for line, row in rows if row['kind'] in ('tool', 'tool-error')
              and intent_line < line < returned_line]
    markers = [(line, row) for line, row in rows if row['kind'] == _MARK]
    request = slot['declared']['args']['request']
    until, witness = sampling.get('until'), sampling.get('witness')
    provider = export['provider']
    _require(0 < len(native) == len(markers) <= sampling['samples']
             and all(row['scenarioStep']['requestAttempt'] == 1
                     and effect_archive._tool(row, 'inspect', kind=provider, action='snapshot') for _, row in native),
             'Snapshot series requires one successful original native call per sample marker')
    effect_archive._require_endpoint([row for _, row in native], world, 'Snapshot series native call')
    guard_lines = [line for line, row in guards if row['kind'] == _GUARD
                   and row['scenarioStep']['requestAttempt'] == 1]
    samples, previous = [], None
    prior_marker = intent_line
    for index, ((line, row), (mark_line, marker)) in enumerate(zip(native, markers, strict=True), 1):
        _require(not samples or until is None
                 or samples[-1]['comparison']['matchingStreak'] < until['consecutiveSamples'],
                 'Snapshot series continues after its declared convergence')
        raw, cursor, nonce = effect_archive._snapshot(row, export, request, world, admitted, previous)
        expected = {'runId': world['runId'], 'step': slot['proof']['step'], 'provider': provider,
                    'sampleNumber': index, 'requestNonce': nonce, 'sample': cursor}
        _require(prior_marker < line < mark_line < returned_line
                 and all(json_equal(marker.get(key), value) for key, value in expected.items())
                 and any(prior_marker < point < line for point in guard_lines)
                 and any(line < point < mark_line for point in guard_lines),
                 'Snapshot series marker or native call is outside its original ordered world guards')
        times = ['requestedAtMonotonicNs', 'receivedAtMonotonicNs']
        sample = {'result': raw, 'sample': cursor, **inspect_series.require_sample_module_digest(marker, module_digest)}
        if witness is not None:
            prior = samples[-1]['witness'] if samples else None
            projection = inspect_series.project_witness(raw, prior, witness)
            _require(json_equal(marker.get('witness'), projection),
                     'Snapshot series witness identity or conditions differ from the original native reply')
            sample['witness'] = projection
        if until is not None:
            comparison = inspect_series._compare(raw, samples, until)
            _require(json_equal(marker.get('comparison'), comparison),
                     'Snapshot series convergence comparison differs from the original native reply')
            sample['comparison'] = comparison
        if witness is not None or until is not None:
            times.append('acceptedAtMonotonicNs')
        _require(all(key in sample or key not in marker for key in ('comparison', 'witness'))
                 and ('acceptedAtMonotonicNs' in times or 'acceptedAtMonotonicNs' not in marker),
                 'Snapshot series marker has undeclared comparison or acceptance evidence')
        stamps = [marker.get(key) for key in times]
        _require(all(type(stamp) is int for stamp in stamps) and stamps == sorted(stamps)
                 and slot['started'] <= stamps[0] <= stamps[-1] <= slot['finished']
                 and (not samples or samples[-1][times[-1]] <= stamps[0]),
                 'Snapshot series host timestamps are outside their original ordered step window')
        sample.update(zip(times, stamps))
        samples.append(sample)
        previous, prior_marker = cursor, mark_line
    derived = inspect_series._result(samples, True, until)
    _require((len(samples) == sampling['samples'] or derived.get('convergence', {}).get('status') == 'matched')
             and json_equal(derived, slot['raw']['result']),
             'Archived snapshot series differs from the original observations')
    return derived, [line for line, _ in native], [line for line, _ in markers]


def verify(directory, section, index):
    """Verify one completed series using the scenario, receipts and native journal."""
    output = {'schemaVersion': 1, 'scope': 'owned-snapshot-series', 'status': 'unverified'}
    try:
        directory = Path(directory).absolute()
        _entries(directory, directory=True)
        state, _ = _read_json(directory / 'state.json', _MAX_WINDOW)
        scenario, scenario_hash = _read_json(directory / 'scenario.json')
        run_id = state['id']
        _require(type(run_id) is str and _RUN_ID.fullmatch(run_id) and state.get('done') is True
                 and state.get('scenarioHash') == scenario_hash and json_equal(state.get('scenario'), scenario),
                 'Snapshot series requires a finalized run with its original scenario')
        validate(scenario, state.get('configuration'))
        _require(section in ('steps', 'postSteps') and type(index) is int
                 and 0 <= index < len(scenario.get(section, ())), 'Select a declared snapshot series step')
        step = scenario[section][index]
        args = step.get('args', {})
        _require(step['tool'] == 'test-extension' and ('sampling' in args or step.get('poll') is True)
                 and effect_witness.FIELD not in args,
                 'Select a standalone snapshot series step without an effect witness')
        sampling = inspect_series.sampling_for_step(step)
        plan = effect_archive._plan(directory, state, scenario)
        record = plan[f'{section}:{index}']
        export = record['export']
        _require(export['kind'] == inspect_extension.KIND and export['responseContract'] == 'owned-snapshot-v2',
                 'Snapshot series replay requires the nonce-correlated owned-snapshot-v2 contract')
        paths = list(directory.glob(f'scenario-step-{section}-{index:03d}-*.receipt.json'))
        _require(len(paths) == 1, 'Snapshot series requires one original step receipt')
        slot = read_step_receipt(directory, paths[0], section, index, step, run_id, response_limit=_MAX_WINDOW)
        _require(slot['proof']['requestAttempts'] == 1, 'Snapshot series requires one declared attempt')
        output.update(runId=run_id, scenarioSha256=scenario_hash, section=section, index=index)
        source = state['executorHashes']
        required_sources = {'test_extension.py', 'inspect_extension.py', 'inspect_series.py'}
        if step.get('poll') is True:
            required_sources.add('scenarios.py')
        _require(required_sources <= source.keys(),
                 'Snapshot series lacks its original executor source pins')
        output['executorSource'] = _archived_source_proof(directory, source)
        _require(test_extension.archive_endpoint_evidence(directory, state),
                 'Snapshot series replay requires original owned DevBench endpoint evidence')
        evidence = slot['raw']['evidence']
        world = {'runId': run_id, 'scenarioSha256': scenario_hash,
                 **{key: evidence[key] for key in ('gameEdition', 'game', 'worldGeneration', 'port')}}
        edition, game, generation, port = (world[key] for key in ('gameEdition', 'game', 'worldGeneration', 'port'))
        _require(edition in ('se', 'vr') and edition == state['gameEdition'] == state['configuration']['game_edition']
                 and qualification_modules._valid_game(game)
                 and ntpath.basename(game['path']).casefold() == ('skyrimse.exe' if edition == 'se' else 'skyrimvr.exe')
                 and sum(row.get('role') == 'game' and json_equal(row.get('identity'), game)
                         for row in state['owned']) == 1
                 and type(generation) is int and generation > 0 and type(port) is int and 1 <= port <= 65535,
                 'Snapshot series lacks an exact owned game process, world or endpoint')
        receipt_samples = slot['raw']['result']['samples']
        _require(type(receipt_samples) is list and 0 < len(receipt_samples) <= sampling['samples'],
                 'Snapshot series receipt has an invalid sample count')
        nonces = {sample['result']['sample']['requestNonce'] for sample in receipt_samples}
        _require(len(nonces) == len(receipt_samples) and all(type(nonce) is str for nonce in nonces),
                 'Snapshot series receipt repeats an invocation nonce')
        rows, guards, probe_history, admission, journal_sha = _journal(
            directory / 'steps.jsonl', slot, export['provider'], nonces)
        extent = _wrapper(slot, rows, record, world)
        capabilities = producer_timing.required_capabilities(plan, export['provider'])
        admitted, admission_line, admitted_plan = effect_archive._admit(
            admission, export, state, world, extent[0], capabilities)
        pin = export['providerModule']
        qualification_modules.require_image(pin['basename'].casefold(), pin['sha256'], admitted['module'],
                                            mapped_only=True)
        provider = {'identifier': export['provider'], 'version': export['providerVersion'],
                    'module': admitted['module'], 'inputSchemaSha256': admitted['inputSchemaSha256']}
        _require(json_equal(evidence.get('provider'), provider),
                 'Snapshot series wrapper differs from the original provider admission')
        module_digest = None
        module_version = test_extension.archive_series_module_evidence(directory, state)
        if export.get('requiredModules'):
            _require(module_version, 'Snapshot series replay requires per-sample required-module evidence')
            images = effect_archive._required_modules([record], [slot], admitted_plan)
            for required_pin in export['requiredModules']:
                name = required_pin['basename']
                qualification_modules.require_image(name, required_pin['sha256'], images[name], mapped_only=True)
            module_digest = digest(images)
        series, native_lines, marker_lines = _rows(
            slot, rows, guards, extent, export, admitted, world, module_digest, sampling)
        lifecycle = effect_archive._lifecycle(guards, native_lines[0], native_lines[-1], extent[1],
                                              world, [slot], probe_history)
        output.update(status='verified', world=world, evidence=slot['proof'], lifecycle=lifecycle,
                      provider=provider, journalSha256=journal_sha, providerAdmissionLine=admission_line,
                      nativeLines=native_lines, markerLines=marker_lines,
                      **{key: value for key, value in series.items() if key != 'samples'})
        if 'witness' in sampling:
            output['witness'] = series['samples'][-1]['witness']
    except _PROOF_ERRORS as error:
        output['reason'] = str(error)
    return output


def main(args=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-snapshot-series')
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--section', choices=('steps', 'postSteps'), default='steps')
    parser.add_argument('--index', type=int, required=True, help='Zero-based snapshot series step index')
    options = parser.parse_args(args)
    result = verify(options.run_directory, options.section, options.index)
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'verified' else 2
