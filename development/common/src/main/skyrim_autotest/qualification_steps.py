"""Read and corroborate the original declarative receipts for a full qualification."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from .semantic_companion import canonical_hash as digest
from .restart_budget import step_identity
from .scenarios import VR_PROBE_KINDS, first_step_failure, retryable_observation, validate
from . import inventory_events
from .storage import json_checks


_RECEIPT = re.compile(r'scenario-step-(steps|postSteps)-([0-9]{3,})-([0-9a-f]{32})\.receipt\.json\Z')
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_NONCE = re.compile(r'[0-9a-f]{32}\Z')
_JSON_LIMIT = 16 * 1024**2
_JOURNAL_LIMIT = 512 * 1024**2


def _is_digest(value):
    return type(value) is str and _SHA256.fullmatch(value) is not None


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _artifact(path, limit):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
            or not 0 < info.st_size <= limit):
        raise ValueError('Invalid qualification evidence file: ' + path.name)
    signature = _signature(info)
    with path.open('rb') as stream:
        if _signature(os.fstat(stream.fileno())) != signature:
            raise ValueError('Qualification evidence was replaced before reading: ' + path.name)
        yield stream
        if _signature(os.fstat(stream.fileno())) != signature or _signature(path.lstat()) != signature:
            raise ValueError('Qualification evidence changed during reading: ' + path.name)


_JSON_CHECKS = json_checks('Qualification evidence contains a duplicate JSON key',
                           'Qualification evidence contains a non-finite JSON value: {}')


def _decode(data):
    return json.loads(data, **_JSON_CHECKS)


def journal_rows(path, hasher=None, *, require_kind=False):
    """Read a stable, bounded journal once. Hash the original bytes, including newlines."""
    decoder = json.JSONDecoder(**_JSON_CHECKS)
    consumed = 0
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for number, raw in enumerate(iter(lambda: stream.readline(_JSON_LIMIT + 1), b''), 1):
            consumed += len(raw)
            if len(raw) > _JSON_LIMIT or consumed > _JOURNAL_LIMIT or not raw.endswith(b'\n'):
                raise ValueError(f'Qualification journal is oversized or has a partial final line at row {number}')
            if hasher is not None:
                hasher.update(raw)
            row = decoder.decode(raw.decode('utf-8')) if raw.startswith(b'{') else _decode(raw)
            if type(row) is not dict or (require_kind and type(row.get('kind')) is not str):
                raise ValueError(f'Malformed journal row {number}')
            yield number, len(raw), row
        if consumed != os.fstat(stream.fileno()).st_size:
            raise ValueError('Journal changed during verification')


def _read_json(path, limit=_JSON_LIMIT):
    with _artifact(path, limit) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Qualification response exceeds the JSON bound: ' + path.name)
    return _decode(data), hashlib.sha256(data).hexdigest()


class IncompleteStepReceipt(ValueError):
    """A receipt identifies the declared step but has no completed result."""


def read_step_receipt(directory, path, section, index, step, run_id, *, response_limit=_JSON_LIMIT, configuration=None):
    match = _RECEIPT.fullmatch(path.name)
    if match is None or match.group(1, 2) != (section, f'{index:03d}'):
        raise ValueError('Unexpected qualification receipt filename: ' + path.name)
    identifier = match[3]
    expected = step_identity(section, index, step)
    asserted = bool(step.get('assert'))
    mismatch = 'Qualification receipt is incomplete or differs from its declared step: ' + path.name
    record, record_hash = _read_json(path)
    if (type(record) is not dict or type(record.get('schemaVersion')) is not int
            or record['schemaVersion'] != 1 or record.get('contract') != 'scenario-step-receipt/1'
            or record.get('runId') != run_id or record.get('receiptId') != identifier
            or digest(record.get('step')) != digest(expected)
            or record.get('stepSha256') != digest(step) or record.get('tool') != step['tool']):
        raise ValueError(mismatch)
    if record.get('status') in ('started', 'failed', 'interrupted'):
        raise IncompleteStepReceipt(mismatch)
    if (record.get('status') != ('passed' if asserted else 'observed')
            or 'failure' in record or 'lastReply' in record):
        raise ValueError(mismatch)
    attempts = record.get('requestAttempts')
    started, finished = record.get('startedMonotonicNs'), record.get('finishedMonotonicNs')
    if (type(attempts) is not int or attempts < 1 or (attempts != 1 and step.get('poll') is not True)
            or type(started) is not int or type(finished) is not int or not 0 < started <= finished):
        raise ValueError('Qualification receipt attempt count or timing is invalid: ' + path.name)
    response = record.get('response')
    filenames = {f'step-{index:03d}.json', path.name.removesuffix('.receipt.json') + '.response.json'}
    if (type(response) is not dict or set(response) != {'file', 'sha256'}
            or type(response['file']) is not str or response['file'] not in filenames or not _is_digest(response['sha256'])):
        raise ValueError('Qualification receipt does not name its own flat response: ' + path.name)
    raw, raw_hash = _read_json(directory / response['file'], response_limit)
    if raw_hash != response['sha256']:
        raise ValueError('Qualification response byte hash differs: ' + response['file'])
    failure = first_step_failure(raw, step, configuration)
    if failure is not None:
        raise ValueError(f'Qualification response fails {failure[0]} at {failure[1]}: {path.name}')
    return {'declared': step, 'raw': raw, 'rawDigest': digest(raw),
            'started': started, 'finished': finished, 'lastAttempt': 0,
            'seenAttempts': set(), 'returned': {}, 'native': {},
            'proof': {'receiptId': identifier, 'step': expected, 'tool': step['tool'],
                      'status': record['status'], 'requestAttempts': attempts,
                      'assertionCount': len(step.get('assert', [])),
                      'receipt': {'file': path.name, 'sha256': record_hash},
                      'response': response}}


def _read_receipts(directory, section, steps, run_id, configuration=None):
    receipts, identifiers, used_responses = {}, set(), set()
    for path in directory.glob('scenario-step-*.receipt.json'):
        match = _RECEIPT.fullmatch(path.name)
        if match is None:
            raise ValueError('Unexpected qualification receipt filename: ' + path.name)
        observed_section, index_text, identifier = match.groups()
        index = int(index_text)
        if (observed_section != section or index_text != f'{index:03d}' or index >= len(steps)
                or index in receipts or identifier in identifiers):
            raise ValueError('Duplicate or unexpected qualification receipt slot: ' + path.name)
        slot = read_step_receipt(directory, path, section, index, steps[index], run_id, configuration=configuration)
        name = slot['proof']['response']['file']
        if name in used_responses:
            raise ValueError('Qualification receipt does not name its own flat response: ' + path.name)
        identifiers.add(identifier)
        used_responses.add(name)
        receipts[index] = slot
    if len(receipts) != len(steps):
        raise ValueError('Missing qualification step receipts')
    ordered = [receipts[index] for index in range(len(steps))]
    if any(before['finished'] > after['started'] for before, after in zip(ordered, ordered[1:])):
        raise ValueError('Qualification step receipt times do not follow scenario order')
    return ordered


def _extension_details(slot, run_id, scenario_sha256):
    raw, step = slot['raw'], slot['declared']
    if type(raw) is not dict or set(raw) != {'extension', 'evidence', 'result'}:
        raise ValueError('Qualification extension response lacks its native wrapper')
    requested = step['args']
    identity = {key: requested[key] for key in ('extension', 'version', 'operation')}
    identity['abiVersion'] = 1
    evidence, payload = raw['evidence'], raw['result']
    if (digest(identity) != digest(raw['extension']) or type(evidence) is not dict
            or evidence.get('runId') != run_id or digest(evidence.get('step')) != digest(slot['proof']['step'])
            or not _is_digest(evidence.get('scenarioSha256')) or not _is_digest(evidence.get('manifestSha256'))
            or (scenario_sha256 is not None and evidence['scenarioSha256'] != scenario_sha256)
            or type(evidence.get('provider')) is not dict or type(payload) is not dict):
        raise ValueError('Qualification extension response does not bind the declared ABI, run and scenario')
    provider = evidence['provider'].get('identifier')
    sample = payload.get('sample')
    nonce = sample.get('requestNonce') if type(sample) is dict else None
    if (type(provider) is not str or not provider or type(nonce) is not str or _NONCE.fullmatch(nonce) is None
            or payload.get('ok') is not True or payload.get('available') is not True or 'sampling' in requested):
        raise ValueError('Qualification extension requires one nonce-correlated native snapshot')
    details = {'provider': provider, 'nonce': nonce, 'resultDigest': digest(payload),
               'contextDigest': digest({'extension': identity, 'evidence': evidence}),
               'scenarioSha256': evidence['scenarioSha256']}
    if 'port' in evidence:
        details['port'] = evidence['port']
    return details


def _step_row(slot, attempt, row, line_number):
    kind, tool = row.get('kind'), row.get('tool')
    expected = slot['proof']['tool']
    extension = slot.get('extension')
    if 'timed' in slot:
        if kind == 'test-extension-returned':
            _store_row(slot['returned'], attempt, row, line_number)
        elif kind == 'test-extension-intent':
            _store_row(slot['intents'], attempt, row, line_number)
        elif 'fixtureRows' in slot and kind == 'interactive-fixture-created':
            _store_row(slot['fixtureRows'], attempt, row, line_number)
        return
    if extension is None:
        if kind == 'tool' and tool == expected:
            _store_row(slot['returned'], attempt, row, line_number)
        elif kind == 'tool-error' and tool == expected:
            raise ValueError('Qualification journal contains a failed outer request')
        return
    if kind == 'test-extension-returned':
        _store_row(slot['returned'], attempt, row, line_number)
    elif kind == 'test-extension-intent':
        _store_row(slot['intents'], attempt, row, line_number)
    elif kind in ('tool', 'tool-error') and tool == 'inspect' and type(row.get('args')) is dict:
        args = row['args']
        if args.get('kind') == extension['provider'] and args.get('action') == 'snapshot':
            if kind == 'tool-error':
                raise ValueError('Qualification extension journal contains a failed native snapshot')
            _store_row(slot['native'], attempt, row, line_number)


def _store_row(target, attempt, row, line_number):
    if attempt == 0 or attempt in target:
        raise ValueError('Duplicate or unattempted qualification journal response')
    target[attempt] = (line_number, row)


def _timed_quit_request(row, line_number, boundary):
    kind = row.get('kind')
    menu_return = kind == 'menu-game-exit-intent' and row.get('stage') == 'mainMenuReturn'
    if kind != 'graceful-game-exit-request' and not menu_return:
        return
    if menu_return:
        from .component_selection import require
        require('se')
        from .se_standard_shutdown import _TO_MENU

        matches = (boundary.get('stockMainMenu') is True and boundary['command'] == 'menu-main-quit'
                   and digest(row.get('intent')) == digest({
                       'game': boundary['game'], 'requestAttempted': True, 'arguments': _TO_MENU}))
    else:
        matches = (not boundary.get('stockMainMenu') and row.get('status') == 'request-intent'
                   and row.get('requestAttempted') is False
                   and all(digest(row.get(key)) == digest(boundary[key])
                           for key in ('game', 'startedMonotonic', 'command')))
    if 'line' in boundary or 'scenarioStep' in row or not matches:
        raise ValueError('Timed qualification has an ambiguous or different owned quit request')
    boundary['line'] = line_number


def _read_journal(path, slots, *, example_provider=None, se_admissions=None, motion_lifecycle=None,
                  timed_exit=None):
    from .component_selection import HAS_SE
    if HAS_SE:
        from . import qualification_se_look as se_look
        from . import qualification_se_motion as se_motion
    elif se_admissions is not None or any('lookRows' in slot or 'motionRows' in slot for slot in slots):
        raise ValueError('SE input evidence requires the SE component')

    by_id = {slot['proof']['receiptId']: slot for slot in slots}
    hasher = hashlib.sha256()
    last_index = -1
    retained_se_bytes = 0
    registry, capabilities, admission = None, None, None
    for line_number, row_bytes, row in journal_rows(path, hasher):
        if timed_exit is not None:
            _timed_quit_request(row, line_number, timed_exit)
        if motion_lifecycle is not None and row.get('kind') in (
                'initial-world-completed', inventory_events.ENVELOPE, inventory_events.VALIDATED):
            retained_se_bytes += row_bytes
            motion_lifecycle.append((line_number, row))
        if (se_admissions is not None and 'scenarioStep' not in row
                and (se_look.admission_row(row) or se_motion.admission_row(row))):
            retained_se_bytes += row_bytes
            if retained_se_bytes > 32 * 1024**2:
                raise ValueError('SE qualification native evidence exceeds the archive bound')
            se_admissions.append((line_number, row))
        if example_provider is not None:
            kind, args = row.get('kind'), row.get('args')
            if kind == 'tool' and row.get('tool') == 'inspect':
                if args == {'kind': 'extensions'}:
                    registry, capabilities = (line_number, row), None
                elif args == {'kind': example_provider, 'action': 'capabilities'}:
                    capabilities = (line_number, row)
            if kind == 'test-extension-admitted':
                admission = registry, capabilities, (line_number, row)
                registry, capabilities = None, None
        if retained_se_bytes > 32 * 1024**2:
            raise ValueError('SE qualification native evidence exceeds the archive bound')
        if 'scenarioStep' not in row:
            continue
        scope = row['scenarioStep']
        if type(scope) is not dict or type(scope.get('receiptId')) is not str:
            raise ValueError('Invalid qualification journal receipt scope')
        slot = by_id.get(scope['receiptId'])
        if slot is None:
            raise ValueError('Qualification journal references an unknown receipt')
        if 'timed' in slot and 'line' in timed_exit:
            raise ValueError('Timed qualification journal continues after the owned quit request')
        attempt, identity = scope.get('requestAttempt'), slot['proof']['step']
        index = identity['index']
        expected_scope = {'receiptId': slot['proof']['receiptId'], 'section': identity['section'],
                          'index': index, 'requestAttempt': attempt}
        if (type(attempt) is not int or not slot['lastAttempt'] <= attempt <= slot['proof']['requestAttempts']
                or index < last_index or digest(scope) != digest(expected_scope)):
            raise ValueError('Qualification journal scope or attempt order differs from the receipt')
        slot['lastAttempt'], last_index = attempt, index
        if attempt:
            slot['seenAttempts'].add(attempt)
        if 'lookRows' in slot and attempt and se_look.native_row(row, slot=slot):
            retained_se_bytes += row_bytes
            slot['lookRows'].append((line_number, row))
        if 'motionRows' in slot and se_motion.native_row(slot, row):
            if attempt != 1:
                raise ValueError('SE movement evidence is outside the single action attempt')
            retained_se_bytes += row_bytes
            slot['motionRows'].append((line_number, row))
        if 'inventoryRows' in slot and row.get('tool') == 'inventory_menu':
            if attempt != 1:
                raise ValueError('Inventory journal response is outside the single action attempt')
            retained_se_bytes += row_bytes
            slot['inventoryRows'].append((line_number, row))
        if 'inventoryInputRows' in slot and (row.get('tool') == 'input' or row.get('kind') == 'se-inventory-input'):
            if attempt != 1:
                raise ValueError('Inventory input is outside the single action attempt')
            retained_se_bytes += row_bytes
            slot['inventoryInputRows'].append((line_number, row))
        if 'inventoryEventRows' in slot and row.get('kind') in (inventory_events.ENVELOPE, inventory_events.VALIDATED):
            if attempt != 1:
                raise ValueError('Inventory event evidence is outside the single action attempt')
            retained_se_bytes += row_bytes
            slot['inventoryEventRows'].append((line_number, row))
        if retained_se_bytes > 32 * 1024**2:
            raise ValueError('SE qualification native evidence exceeds the archive bound')
        _step_row(slot, attempt, row, line_number)
        if 'extension' in slot and attempt in slot['native'] and slot['native'][attempt][0] == line_number:
            slot['admission'] = admission
    return hasher.hexdigest()


def _verify_extension_endpoint(slot, native_line, native_row, returned, context):
    extension = slot['extension']
    intent_line, intent = slot['intents'].get(1, (None, {}))
    intent_evidence = intent.get('evidence')
    intent_evidence = intent_evidence if type(intent_evidence) is dict else {}
    admission = slot.get('admission') or ()
    claims = [extension, native_row, intent_evidence, *(record[1] for record in admission if record)]
    if context is None or not context['endpointEvidence']:
        if not any('port' in claim for claim in claims):
            return
        if context is not None:
            raise ValueError('Qualification extension endpoint fields lack the original evidence version')
    port = extension.get('port')
    identity_fields = ('runId', 'scenarioSha256', 'manifestSha256', 'gameEdition', 'game',
                       'worldGeneration', 'phase', 'step')
    if (type(port) is not int or not 1 <= port <= 65535
            or intent_line is None or intent_line >= native_line
            or digest(intent.get('extension')) != digest(returned.get('extension'))
            or any(digest(intent_evidence.get(key)) != digest(returned['evidence'].get(key)) for key in identity_fields)
            or any(type(claim.get('port')) is not int or claim['port'] != port for claim in claims)):
        raise ValueError('Qualification extension endpoint differs between intent, original tool rows and response')
    if context is not None and (context['port'] != port or len(admission) != 3
                                or any(record is None for record in admission) or admission[-1][0] >= intent_line):
        raise ValueError('Qualification extension admission is outside the owned DevBench endpoint or journal order')
    slot['proof']['journal']['port'] = port


def _verify_journal_result(slot, example_context=None, configuration=None):
    proof, final = slot['proof'], slot['proof']['requestAttempts']
    if len(slot['seenAttempts']) != final or len(slot['returned']) != final:
        raise ValueError('Qualification journal does not corroborate every declared attempt')
    line, returned = slot['returned'][final]
    extension = slot.get('extension')
    if extension is None:
        expected_args = digest(slot['declared'].get('args', {}))
        if any(digest(row.get('args')) != expected_args or 'result' not in row for _, row in slot['returned'].values()):
            raise ValueError('Qualification journal request does not match the declared tool arguments')
        if (digest(returned['result']) != slot['rawDigest']
                or any(not retryable_observation(slot['returned'][index][1]['result'], slot['declared'], configuration)
                       for index in range(1, final))):
            raise ValueError('Qualification journal tool response does not match the declared attempt outcome')
        proof['journal'] = {'returnedLine': line}
        return
    if final != 1 or set(slot['native']) != {final}:
        raise ValueError('Qualification extension lacks one matching native attempt')
    native_line, native_row = slot['native'][final]
    context = {key: returned.get(key) for key in ('extension', 'evidence')}
    if (native_line >= line or digest(context) != extension['contextDigest']
            or native_row['args'].get('requestNonce') != extension['nonce'] or 'result' not in native_row
            or digest(native_row['result']) != extension['resultDigest']):
        raise ValueError('Qualification extension journal does not match its native response or wrapper')
    proof['journal'] = {'returnedLine': line, 'providerLine': native_line}
    _verify_extension_endpoint(slot, native_line, native_row, returned, example_context)


def _verify_timed_step(slot, context, run_id, scenario_sha256):
    proof, raw, record = slot['proof'], slot['raw'], slot['timed']
    identity = {key: record[key] for key in ('extension', 'version', 'operation', 'abiVersion')}
    if (proof['requestAttempts'] != 1 or slot['seenAttempts'] != {1}
            or set(slot['intents']) != {1} or set(slot['returned']) != {1}):
        raise ValueError('Timed qualification lacks one scoped extension attempt, intent and return')
    intent_line, intent = slot['intents'][1]
    return_line, returned = slot['returned'][1]
    evidence = raw['evidence']
    expected = {'runId': run_id, 'scenarioSha256': scenario_sha256, 'manifestSha256': record['manifestSha256'],
                'step': proof['step'], 'gameEdition': context['edition'], 'game': context['game'],
                'worldGeneration': context['generations'][1], 'port': context['port']}
    phase = evidence.get('phase')
    if (set(raw) != {'extension', 'evidence', 'result'} or not isinstance(phase, str) or not phase
            or intent_line >= return_line or not context['endpointEvidence']
            or any(digest(row.get('extension')) != digest(identity) for row in (raw, intent, returned))
            or digest(returned.get('evidence')) != digest(evidence)
            or any(digest(row.get(key)) != digest(value) for row in (evidence, intent['evidence'])
                   for key, value in {**expected, 'phase': phase}.items())):
        raise ValueError('Timed qualification response and journal do not bind the exact post-load world')
    proof['journal'] = {'intentLine': intent_line, 'returnedLine': return_line, 'port': context['port']}


def _verify_timed_fixture(slot):
    from . import actor_domain

    raw, proof = slot['raw'], slot['proof']
    result, evidence = raw['result'], raw['evidence']
    request = slot['declared']['args']['request']
    actor = result['actor']
    reference, base = actor['reference'], actor['base']
    fixture, incarnation = result['fixture'], result['incarnation']
    identity = {'tag': request['tag'], 'reference': reference, 'base': base,
                'creationId': fixture.get('creationId'), 'incarnation': incarnation}
    if (digest(fixture) != digest({'tag': request['tag'], 'status': 'created', 'creationId': identity['creationId']})
            or type(identity['creationId']) is not str or not _NONCE.fullmatch(identity['creationId'])
            or actor_domain.form(reference) != reference or not reference.startswith('0xFF')
            or base != request['base'] or actor.get('loaded3D') is not True
            or type(incarnation) is not dict or not incarnation.get('sessionId')
            or type(incarnation.get('loadGeneration')) is not int or incarnation['loadGeneration'] < 0
            or type(incarnation.get('runtimeHandle')) is not int or incarnation['runtimeHandle'] <= 0
            or set(slot['fixtureRows']) != {1}):
        raise ValueError('Timed qualification requires an original created disposable NPC with a native incarnation')
    line, created = slot['fixtureRows'][1]
    journal = proof['journal']
    if (not journal['intentLine'] < line < journal['returnedLine']
            or any(digest(created.get(key)) != digest(value) for key, value in identity.items())
            or created.get('atomicSnapshot') is not False
            or digest(created.get('position')) != digest(result['placement']['position'])):
        raise ValueError('Timed qualification NPC receipt differs from the original scoped creation row')
    return {**{key: evidence[key] for key in ('manifestSha256', 'game', 'worldGeneration', 'port')},
            'actor': identity, 'section': proof['step']['section'], 'index': proof['step']['index'],
            'receiptId': proof['receiptId'], 'creationLine': line, 'returnedLine': journal['returnedLine']}


def _example_context(directory, scenario, state, modules, saves):
    from . import qualification_example as example
    from .test_extension import MAX_MANIFEST, archive_endpoint_evidence

    if modules is None or saves is None:
        raise ValueError('Standalone ABI example requires verified loaded modules and owned checkpoint')
    plan = state['testExtensionPlan']
    record = example.require_plan(scenario, plan)
    plan_hash = digest(plan)
    manifest_hash = record['manifestSha256']
    pins = state['configuration']['test_extensions']
    if (state['testExtensionPlanSha256'] != plan_hash
            or sum(pin['sha256'] == manifest_hash for pin in pins) != 1):
        raise ValueError('Standalone ABI example archived plan or configuration manifest pin differs')
    edition, game = modules['edition'], modules['game']
    image = modules['images'][example.DLL.casefold()]
    if image['sha256'] != record['export']['providerModule']['sha256']:
        raise ValueError('Standalone ABI example manifest DLL does not match the loaded image')
    manifest_dir = directory / 'test-extensions'
    info = manifest_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Standalone ABI example manifest directory must be an ordinary archive directory')
    with _artifact(manifest_dir / (manifest_hash + '.json'), MAX_MANIFEST) as stream:
        example.verify_manifest(record, stream.read(MAX_MANIFEST + 1), edition)
    checkpoint = saves['ownedCheckpoint']
    transition = state['probeFixtureTransition' if edition == 'vr' else 'initialWorldTransition']
    if (transition['afterGame'] != game or transition['worldGeneration'] != checkpoint['beforeGeneration']
            or checkpoint['game'] != {key: game[key] for key in ('pid', 'birth')}):
        raise ValueError('Standalone ABI example world does not match the playable fixture and owned save')
    endpoint_evidence = archive_endpoint_evidence(directory, state)
    port = state.get('port')
    if endpoint_evidence and (type(port) is not int or not 1 <= port <= 65535):
        raise ValueError('Qualification lacks the owned DevBench endpoint in state')
    return {'record': record, 'game': game, 'image': image, 'edition': edition, 'planSha256': plan_hash,
            'state': state, 'endpointEvidence': endpoint_evidence, 'port': port,
            'generations': (checkpoint['beforeGeneration'], checkpoint['afterGeneration'])}


def verify(directory, scenario, run_id, *, scenario_sha256=None, inventory_movie=None,
           qualification_state=None, modules=None, saves=None):
    """Return compact, hash-pinned step evidence after checking the original journal."""
    from .qualification_timing import span

    if type(run_id) is not str or not run_id or (scenario_sha256 is not None and not _is_digest(scenario_sha256)):
        raise ValueError('Invalid qualification run identity or scenario hash')
    configuration = (qualification_state or {}).get('configuration')
    validate(scenario, configuration)
    section = 'postSteps' if scenario.get('kind') in VR_PROBE_KINDS else 'steps'
    steps = scenario.get(section, [])
    if not steps:
        raise ValueError('Full qualification needs declarative scenario steps')
    directory = Path(directory)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Qualification evidence root must be a regular directory')
    slots = _read_receipts(directory, section, steps, run_id, configuration)
    timing = span(scenario)
    timed_slots = []
    if timing is not None:
        if qualification_state is None or scenario_sha256 is None:
            raise ValueError('Timed qualification requires the original run state and scenario hash')
        timed_section, first_index, last_index = timing
        timed_slots = slots[first_index:last_index + 1]
        for index, slot in enumerate(timed_slots, start=first_index):
            slot.update(timed=qualification_state['testExtensionPlan'][f'{timed_section}:{index}'], intents={})
        timed_slots[0]['fixtureRows'] = {}
    if inventory_movie is not None:
        from . import inventory_movie as inventory
    for slot in slots:
        if slot['proof']['tool'] == 'test-extension' and 'timed' not in slot:
            slot['extension'] = _extension_details(slot, run_id, scenario_sha256)
            slot['intents'] = {}
        action = inventory.input_action(slot['declared']) if inventory_movie is not None else None
        if action:
            if slot['proof']['requestAttempts'] != 1:
                raise ValueError('Inventory qualification requires a single action attempt')
            slot.update(inventoryAction=action, inventoryRows=[], inventoryInputRows=[], inventoryEventRows=[])
    extensions = [slot['extension'] for slot in slots if 'extension' in slot]
    if (len({row['nonce'] for row in extensions}) != len(extensions)
            or len({row['scenarioSha256'] for row in extensions}) > 1):
        raise ValueError('Qualification extension evidence reuses a nonce or changes scenario')
    context, example_provider = None, None
    se_admissions = None
    inventory_cell = None
    inventory_world = None
    timed_exit = None
    if qualification_state is not None:
        from . import qualification_example as example
        context = _example_context(directory, scenario, qualification_state, modules, saves)
        example_provider = example.PROVIDER
        if timed_slots:
            context['timedExports'] = [slot['timed']['export'] for slot in timed_slots]
            quit_request = qualification_state['gracefulGameExit']
            timed_exit = {key: quit_request[key] for key in ('game', 'startedMonotonic', 'command')}
            if context['edition'] == 'se':
                from .qualification_run import standard_se_scenario

                timed_exit['stockMainMenu'] = (
                    standard_se_scenario(scenario)
                    and qualification_state.get('configuration', {}).get('se_shutdown') == 'main-menu-v1')
            quit_start = timed_exit['startedMonotonic']
            if (digest(timed_exit['game']) != digest(context['game']) or type(quit_start) not in (int, float)
                    or not timed_slots[-1]['finished'] / 1e9 <= quit_start < 2**53):
                raise ValueError('Timed qualification did not complete before the owned quit request')
        if context['edition'] == 'se':
            from . import qualification_se_look as se_look
            from . import qualification_se_motion as se_motion
            from .qualification_run import canonical_scenario
            if canonical_scenario('se', scenario):
                se_admissions = []
                initial = qualification_state['initialWorldTransition']
                inventory_cell = initial['scene']['cell']['formId']
                inventory_world = (initial['afterGame'], initial['worldGeneration'])
                for slot in slots:
                    if se_look.tracks_step(slot):
                        slot['lookRows'] = []
                    if se_motion.tracks_step(slot):
                        slot['motionRows'] = []
    journal = directory / 'steps.jsonl'
    journal_hash = _read_journal(journal, slots, example_provider=example_provider, se_admissions=se_admissions,
                                 timed_exit=timed_exit)
    if timed_exit is not None and 'line' not in timed_exit:
        raise ValueError('Timed qualification lacks the original owned quit request')
    inventory_sample = (inventory_movie or {}).get('sampleId', 0)
    for slot in slots:
        if 'timed' in slot:
            _verify_timed_step(slot, context, run_id, scenario_sha256)
        else:
            _verify_journal_result(slot, context, configuration)
        if 'inventoryAction' in slot:
            from .qualification_inventory import verify_pulses
            action, pin = slot['inventoryAction'], inventory_movie['sha256']
            slot['proof']['inventoryWindow'] = inventory.verify_journal_samples(
                slot['inventoryRows'], slot['raw'], action, slot['proof']['journal']['returnedLine'],
                expected_sha256=pin, expected_cell=inventory_cell, previous_sample=inventory_sample)
            inventory_sample = inventory.verify_action(slot['raw'], action, pin, inventory_sample)
            slot['proof']['inventoryMovieSampleId'] = inventory_sample
            slot['proof']['inventoryInputPulses'] = verify_pulses(slot, run_id)
            slot['proof']['inventoryMenuEvents'] = inventory_events.observe(
                slot['inventoryEventRows'], slot['proof']['inventoryWindow'], slot['proof']['journal']['returnedLine'],
                action, expected_world=inventory_world)
    if context is not None:
        previous = None
        for slot, generation in zip((slot for slot in slots if 'extension' in slot), context['generations'], strict=True):
            previous = example.verify_sample(slot, context, generation, previous)
    if inventory_movie is not None and inventory_sample <= inventory_movie['sampleId']:
        raise ValueError('Full SE qualification has no witnessed Inventory action')
    if se_admissions is not None:
        se_motion.verify(slots, qualification_state, modules, se_admissions)
        se_look.verify(slots, qualification_state, modules, se_admissions)
    result = {'schemaVersion': 1, 'section': section, 'count': len(slots),
              'journal': {'file': journal.name, 'sha256': journal_hash},
              'steps': [slot['proof'] for slot in slots]}
    if timed_slots:
        result['timedFixture'] = _verify_timed_fixture(timed_slots[0])
        result['timedFixture']['quitRequestLine'] = timed_exit['line']
    return result
