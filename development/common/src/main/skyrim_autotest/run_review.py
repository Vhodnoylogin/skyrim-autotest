"""Collect bounded per-run executor evidence and suggest follow-up from it."""
from collections import Counter
from datetime import datetime
import json
import ntpath
from pathlib import Path
import re
import sys

from .actor_domain import form
from .api_contract import NPC_IDENTITY_FIELDS, NPC_IDENTITY_OUTCOMES
from .exit_projection import first_exit_observation, terminal_exit_observation
from .qualification_steps import _decode
from .semantic_companion import canonical_hash as digest
from .run_outcomes import ASSERTION_FAILURES, project as project_outcomes
from .collected_fault import collected_game_faults
from .readiness_reads import _abandoned_timeout


HTTP_ERROR = re.compile(r'^HTTP ([45][0-9]{2})\b(?: api/tool/([^:\s]+):)?')
DRIVER_COMMAND = re.compile(r'[a-f0-9]{32}')
SCENARIO_GATE_CODE = re.compile(r'[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*')
COLLECTION_EVENTS = ('evidence-collected', 'collect-error', 'recovery-collection-preserved')
RESTART_COLLECTION = re.compile(r'before-restart-[1-9][0-9]{0,8}')
PROFILE_ORDER_FILES = ('plugins.txt', 'loadorder.txt')
PROFILE_BOOT_FILES = ('modlist.txt', *PROFILE_ORDER_FILES)
PROFILE_VERIFICATION = re.compile(r'[a-z][a-z0-9-]{0,63}')
SHA256 = re.compile(r'[a-f0-9]{64}')


def collection_event(row, phase, line):
    """Project one original collection record without paths, error text or artifacts."""
    kind = row['kind']
    position = {'line': line, 'phase': phase, 'event': kind}
    malformed = {**position, 'valid': False}
    if kind == 'recovery-collection-preserved':
        checkpoint = row.get('checkpoint')
        legacy = row.get('legacyCheckpointUnavailable')
        if not isinstance(checkpoint, dict) or type(legacy) is not bool or legacy != (not checkpoint):
            return malformed
        manifest_digest = checkpoint.get('manifestSha256')
        if manifest_digest is not None and (not isinstance(manifest_digest, str)
                                            or re.fullmatch(r'[0-9a-f]{64}', manifest_digest) is None):
            return malformed
        segment = 'final'
    elif 'segment' not in row:
        # The runner's outer collector exception occurs only during final collection.
        if (kind == 'collect-error' and phase == 'stop-and-restore'
                and row.get('restorationStillRequired') is True and isinstance(row.get('error'), str)):
            return {**position, 'valid': True, 'segment': 'final', 'collectorException': True}
        return malformed
    else:
        segment = row['segment']
        if segment is None:
            segment = 'final'
        elif not isinstance(segment, str) or not RESTART_COLLECTION.fullmatch(segment):
            return malformed

    evidence = {**position, 'valid': True, 'segment': segment}
    if kind == 'collect-error':
        if not isinstance(row.get('path'), str) or not isinstance(row.get('error'), str):
            return malformed
        return {**evidence, 'collectorException': False}
    complete = row.get('complete')
    errors = row.get('errors')
    if not isinstance(errors, list) or any(not isinstance(error, dict) for error in errors):
        return malformed
    if kind == 'recovery-collection-preserved':
        if complete is not None and type(complete) is not bool:
            return malformed
        return {**evidence, 'completeSoFar': complete, 'recordedErrorCount': len(errors),
                'checkpointRecorded': not legacy, 'manifestDigestRecorded': manifest_digest is not None}
    artifacts = row.get('artifacts')
    if (type(complete) is not bool or not isinstance(artifacts, list)
            or any(not isinstance(artifact, dict) for artifact in artifacts)):
        return malformed
    return {**evidence, 'completeSoFar': complete, 'artifactCount': len(artifacts), 'segmentErrorCount': len(errors)}


def driver_tick(value):
    return value if type(value) is int and 0 <= value < 2**63 else None


def record_driver(row, phase, counts, publications, acknowledgements):
    """Count file-driver writes and their matching acceptance receipts."""
    result = row.get('result')
    action = row.get('action')
    if not isinstance(result, dict) or result.get('protocolVersion') != 2:
        return
    if action in ('publish', 'release') and result.get('published') is True:
        counts[phase, action] += 1
        publication = result.get('publication')
        valid = False
        if isinstance(publication, dict) and publication.get('version') == 2:
            command, sequence = publication.get('command'), publication.get('sequence')
            if (isinstance(command, str) and DRIVER_COMMAND.fullmatch(command)
                    and type(sequence) is int and 0 < sequence < 2**63):
                tick = driver_tick(publication.get('publishedTickMs'))
                publications.setdefault(command, []).append((phase, sequence, tick))
                valid = True
        if not valid:
            counts[phase, 'uncorrelated'] += 1
    elif action == 'status':
        counts[phase, 'status'] += 1
    command, sequence = result.get('command'), result.get('sequence')
    if (action in ('publish', 'release', 'status') and result.get('acknowledgedByDriver') is True
            and isinstance(command, str) and command in publications
            and type(sequence) is int and 0 < sequence < 2**63):
        writes = publications[command]
        if len(writes) == 1 and sequence >= writes[0][1]:
            _, issued_sequence, published = writes[0]
            observed = driver_tick(result.get('observedTickMs'))
            delay = observed - published if observed is not None and published is not None and observed >= published else None
            if command not in acknowledgements or acknowledgements[command] is None:
                acknowledgements[command] = None if delay is None else (sequence == issued_sequence, delay)


def native_sampling_window(row, phase):
    name = row.get('name')
    keys = ('samples', 'producerSpanNs', 'minSpanNs', 'maxGapNs', 'maxAllowedGapNs')
    measured = {key: row.get(key) for key in keys}
    if (not isinstance(name, str) or not 0 < len(name) <= 120
            or any(type(value) is not int or not 0 <= value < 2**63 for value in measured.values())):
        return None
    samples, span, minimum, gap, maximum = measured.values()
    if not (samples and minimum and maximum and gap <= span):
        return None
    return {'phase': phase, 'name': name, **measured,
            'meetsDeclaredTiming': samples >= 2 and span >= minimum and 0 < gap <= maximum}


def scenario_gate(row, phase):
    name, code = row.get('name'), row.get('reasonCode')
    disposition, required = row.get('disposition'), row.get('required')
    if (disposition not in ('passed', 'blocked', 'failed', 'unavailable') or type(required) is not bool
            or not all(isinstance(value, str) and len(value) <= 96 and SCENARIO_GATE_CODE.fullmatch(value)
                       for value in (name, code))):
        return None
    return {'phase': phase, 'name': name, 'disposition': disposition, 'reasonCode': code, 'required': required}


def game_wait_outcome(row, phase):
    from .game_wait import OUTCOMES
    from .semantic_companion import result_type
    status, code = row.get('status'), row.get('reasonCode')
    hours, elapsed = row.get('requestedGameHours'), row.get('elapsedGameHours')
    if (not isinstance(status, str) or not isinstance(code, str) or code not in OUTCOMES.get(status, ())
            or type(hours) is not int or not 1 <= hours <= 100_000):
        return None
    if status in ('verified', 'calendar-mismatch'):
        if not result_type(elapsed, 'number'):
            return None
    else:
        elapsed = None
    return {'phase': phase, 'status': status, 'reasonCode': code, 'requestedGameHours': hours,
            'elapsedGameHours': elapsed}


def engine_hit_outcome(row, phase):
    if row['kind'] == 'engine-hit-unavailable':
        return {'phase': phase, 'status': 'unavailable'}
    event = row.get('event')
    if (type(event) is not dict or type(event.get('flags')) is not int or not 0 <= event['flags'] <= 255
            or any(type(event.get(name)) is not str or not re.fullmatch(r'0x[0-9A-F]{8}', event[name])
                   for name in ('causeForm', 'targetForm', 'sourceForm', 'projectileForm'))):
        return None
    return {'phase': phase, 'status': 'matched', **{name: event[name] for name in (
        'causeForm', 'targetForm', 'sourceForm', 'projectileForm', 'flags')}}


def se_attack_observation(row, phase, line):
    if type(row.get('schemaVersion')) is not int or row['schemaVersion'] != 1:
        return None
    fighting, dispatched = row.get('fightingControls'), row.get('input')
    player, health, native = (row.get(key) for key in ('player', 'health', 'nativeCapture'))
    if (fighting not in ('unobserved', 'enabled', 'disabled', 'unavailable')
            or dispatched not in ('not-sent', 'uncertain', 'accepted')
            or any(type(block) is not dict for block in (player, health, native))):
        return None
    player_status, health_status, capture_status = player.get('status'), health.get('status'), native.get('status')
    samples, count = player.get('samples'), health.get('sampleCount')
    if (player_status not in ('unobserved', 'baseline-busy', 'unavailable', 'transition-unobserved', 'melee-state-sampled')
            or health_status not in ('unobserved', 'unavailable', 'window-no-observed-loss', 'loss-observed')
            or capture_status not in ('unavailable', 'unusable', 'empty', 'records')
            or type(samples) is not list or len(samples) > 6 or type(count) is not int or count < 0):
        return None
    if any(type(sample) is not dict or type(sample.get('attackState')) is not int
           or not 0 <= sample['attackState'] <= 17 or sample['attackState'] == 7
           or type(sample.get('beforeQpc')) is not int or type(sample.get('afterQpc')) is not int
           or not 0 < sample['beforeQpc'] <= sample['afterQpc'] for sample in samples):
        return None
    if ((player_status == 'melee-state-sampled') != any(sample['attackState'] in (2, 3, 5) for sample in samples)
            or any(current['beforeQpc'] < prior['afterQpc'] for prior, current in zip(samples, samples[1:]))):
        return None
    if dispatched != 'accepted' and (samples or count or player_status in ('transition-unobserved', 'melee-state-sampled')
                                     or health_status in ('window-no-observed-loss', 'loss-observed')
                                     or capture_status != 'unavailable'):
        return None
    if ((dispatched == 'accepted' and fighting != 'enabled')
            or (health_status in ('window-no-observed-loss', 'loss-observed') and not count)):
        return None
    record_count = native.get('recordCount')
    if capture_status in ('empty', 'records'):
        if type(record_count) is not int or not 0 <= record_count <= 32 or (record_count == 0) != (capture_status == 'empty'):
            return None
    elif 'recordCount' in native:
        return None
    return {'phase': phase, 'line': line, 'fightingControls': fighting, 'input': dispatched,
            'playerAttackState': player_status, 'playerSampleCount': len(samples), 'targetHealth': health_status,
            'targetSampleCount': count, 'nativeCapture': capture_status, 'capturedRecords': record_count}


def native_papyrus_refusal(args, result):
    """Recognize a provider refusal inside a successfully returned typed call."""
    if (not isinstance(args, dict) or args.get('action') != 'call'
            or not isinstance(result, dict) or result.get('called') is not True
            or result.get('returnedType') != 'string' or result.get('ok') is False
            or result.get('error') or result.get('isError')):
        return None
    script, function = args.get('script'), args.get('function')
    if not all(isinstance(name, str) and len(name) <= 96 and name.isidentifier() for name in (script, function)):
        return None
    raw = result.get('returned')
    if not isinstance(raw, str) or len(raw) > 16384 or not raw.lstrip().startswith('{'):
        return None
    try:
        reply = _decode(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(reply, dict) or reply.get('status') != 'refused':
        return None
    if 'providerRefusal' in reply:
        reason = refusal_code(reply)
        return (script, function, reason, True) if reason is not None else None
    version, reason = reply.get('schemaVersion'), reply.get('reason')
    if type(version) is int and version > 0 and _bounded_code(reason):
        return script, function, reason, False
    return None


def _bounded_code(value):
    return isinstance(value, str) and len(value) <= 96 and SCENARIO_GATE_CODE.fullmatch(value) is not None


def refusal_code(reply):
    """Read the versioned refusal carried alongside a provider's own response schema."""
    diagnostic = reply.get('providerRefusal')
    if (reply.get('status') != 'refused' or reply.get('ok') is True or not isinstance(diagnostic, dict)
            or diagnostic.keys() != {'schemaVersion', 'reasonCode'}
            or type(diagnostic['schemaVersion']) is not int or diagnostic['schemaVersion'] != 1
            or not _bounded_code(diagnostic['reasonCode'])):
        return None
    return diagnostic['reasonCode']


def _inspect_refusal(args, result):
    if (not isinstance(args, dict) or args.get('action', 'snapshot') != 'snapshot'
            or not isinstance(result, dict) or result.get('ok') is not False
            or result.get('error') or result.get('isError')):
        return None
    provider = args.get('kind')
    if not _bounded_code(provider) or result.get('provider') != provider:
        return None
    code = refusal_code(result)
    return {'provider': provider, 'reasonCode': code} if code is not None else None


def _reported_refusal(row, raw, phase, line):
    tool = row['tool']
    args, result = row.get('args'), row.get('result')
    if tool == 'papyrus':
        refusal = native_papyrus_refusal(args, result)
        if refusal is None:
            return None
        script, function, code, versioned = refusal
        fields = {'script': script, 'function': function, 'reasonCode': code}
    else:
        fields = _inspect_refusal(args, result)
        if fields is None:
            return None
        versioned = True
    try:
        # A duplicate field in the outer row makes the source ambiguous even
        # when the provider's returned string is valid.
        _decode(raw)
    except (ValueError, RecursionError):
        return None
    event = {'phase': phase, 'line': line, 'tool': tool, **fields}
    scope = row.get('scenarioStep')
    if (versioned and isinstance(scope, dict) and scope.keys() == {'section', 'index', 'receiptId', 'requestAttempt'}
            and scope['section'] in ('steps', 'postSteps')
            and type(scope['index']) is int and 0 <= scope['index'] < 2**32
            and type(scope['requestAttempt']) is int and 0 < scope['requestAttempt'] < 2**32
            and isinstance(scope['receiptId'], str) and DRIVER_COMMAND.fullmatch(scope['receiptId'])):
        event['scenarioStep'] = scope
    return event, versioned


def devbench_capability_check(row, phase):
    tool = row.get('tool')
    if row.get('kind') == 'devbench-capability' and tool == 'npc_persistence':
        stage, outcome, fields = row.get('stage'), row.get('outcome'), row.get('mismatchedFields')
        if (row.get('action') == 'identity' and stage in ('before-scenario', 'before-fixture-creation')
                and isinstance(outcome, str) and outcome in NPC_IDENTITY_OUTCOMES
                and isinstance(fields, list) and len(fields) <= len(NPC_IDENTITY_FIELDS) + 1
                and all(isinstance(key, str) and (key in NPC_IDENTITY_FIELDS or key in ('inputSchema', 'required'))
                        for key in fields)):
            return {'phase': phase, 'tool': tool, 'action': 'identity', 'stage': stage,
                    'outcome': outcome, 'mismatchedFields': fields}
        return None
    if not (row.get('kind') == 'tool-error' and isinstance(tool, str)
            and len(tool) <= 96 and SCENARIO_GATE_CODE.fullmatch(tool)):
        return None
    error = row.get('error')
    prefix = f'HTTP 404 api/tool/{tool}: '
    if not isinstance(error, str) or len(error) > 4096 or not error.startswith(prefix):
        return None
    # Historical step ledgers serialize the response body followed by optional HTTP headers.
    try:
        body, _ = json.JSONDecoder().raw_decode(error[len(prefix):].lstrip())
    except (ValueError, RecursionError):
        return None
    if body != {'code': 404, 'error': f"unknown tool '{tool}' (not registered in this game; see inspect kind=registrants)"}:
        return None
    args = row.get('args')
    action = 'identity' if tool == 'npc_persistence' and isinstance(args, dict) and args.get('action') == 'identity' else None
    return {'phase': phase, 'tool': tool, 'action': action, 'stage': 'tool-call',
            'outcome': 'tool-not-registered', 'mismatchedFields': []}


def world_observer_availability(row, phase, counts, reference_counts):
    args, result = row.get('args'), row.get('result')
    if (not isinstance(args, dict) or args.get('kind') != 'world_observer'
            or args.get('action', 'snapshot') != 'snapshot' or not isinstance(result, dict)
            or type(result.get('schemaVersion')) is not int or result['schemaVersion'] != 1
            or result.get('ok') is not True or result.get('phase') != 'skse_main_thread_task'):
        return
    for domain in ('physics', 'render'):
        entry = result.get(domain)
        status = entry.get('status') if isinstance(entry, dict) else None
        if status in ('available', 'partial', 'unavailable'):
            counts[phase, domain, status, domain == 'physics' and 'physics' in args] += 1

    requested, observed = args.get('refs'), result.get('refs')
    if not isinstance(requested, list) or not isinstance(observed, list):
        return
    try:
        requested_forms = {form(reference) for reference in requested}
    except ValueError:
        return
    loaded = {}
    for entry in observed:
        identity = entry.get('identity') if isinstance(entry, dict) else None
        if not isinstance(identity, dict):
            continue
        try:
            reference = form(identity.get('form'))
        except ValueError:
            continue
        if reference not in requested_forms:
            continue
        if reference in loaded:
            return
        loaded[reference] = (entry.get('loaded3D') if entry.get('status') == 'available' else None)
    for reference, present in loaded.items():
        if type(present) is bool:
            reference_counts[phase, reference, present] += 1


def capture_receipt(row, phase):
    args, result = row.get('args'), row.get('result')
    if (not isinstance(args, dict) or args.get('action', 'capture') not in ('capture', 'screenshot')
            or not isinstance(result, dict) or result.get('kind') != 'screenshot' or result.get('ok') is not True):
        return None
    flags = {key: result.get(key) for key in ('ok', 'sceneMismatch', 'inconclusive', 'uiExcluded')}
    checkpoint = result.get('checkpointId')
    if (not all(type(value) is bool for value in flags.values()) or not isinstance(checkpoint, str)
            or not checkpoint or args.get('checkpointId', checkpoint) != checkpoint):
        return None
    requested, provider = args.get('kind', 'auto'), result.get('provider')
    if (not isinstance(provider, str) or not provider or provider in ('auto', 'providers', 'extensions')
            or requested not in ('auto', provider)):
        return None
    if provider == 'native' and requested == 'auto' and args.get('allowNative') is not True:
        return None
    elapsed = result.get('captureElapsedMs')
    return {'phase': phase, 'method': 'native' if provider == 'native' else 'extension', **flags,
            'captureElapsedMs': elapsed if type(elapsed) is int and elapsed >= 0 else None}


def capture_operation_interval(row, phase):
    timing = row.get('captureOperationInterval')
    if not isinstance(timing, dict) or type(timing.get('schemaVersion')) is not int or timing['schemaVersion'] != 1:
        return None
    status = timing.get('status')
    clock_fields = {}
    if status == 'measured':
        ticks = {key: timing.get(key) for key in ('qpcFrequency', 'requestQpc', 'responseQpc')}
        if (timing.get('clock') != 'windows-qpc'
                or any(type(value) is not int or not 0 <= value < 2**63 for value in ticks.values())
                or ticks['qpcFrequency'] == 0 or ticks['requestQpc'] > ticks['responseQpc']):
            return None
        clock_fields = {'clock': 'windows-qpc', **ticks}
    elif status != 'unavailable':
        return None
    outcome = 'request-error' if row['kind'] == 'tool-error' else 'reply'
    result = row.get('result')
    if outcome == 'reply' and isinstance(result, dict) and (result.get('ok') is False or result.get('isError') or result.get('error')):
        outcome = 'rejected-reply'
    return {'phase': phase, 'status': status, 'outcome': outcome, **clock_fields}


def provider_timeout_body(tool, error):
    prefix = f'HTTP 504 api/tool/{tool}: '
    if not error.startswith(prefix):
        return None
    try:
        # HTTPResponseError may append separate response headers to the JSON body.
        body, _ = json.JSONDecoder().raw_decode(error[len(prefix):].lstrip())
    except (ValueError, RecursionError):
        return None
    if isinstance(body, dict) and type(body.get('code')) is int and body['code'] == 504:
        return body
    return None


def dispatched_papyrus_timeout(args, error):
    """Recognize DevBench's explicit dispatch receipt for this recorded call."""
    if not isinstance(args, dict) or args.get('action') != 'call':
        return False
    script, function = args.get('script'), args.get('function')
    timeout = args.get('timeoutMs', 3000)
    if not all(isinstance(name, str) and name for name in (script, function)) or type(timeout) is not int or timeout <= 0:
        return False
    body = provider_timeout_body('papyrus', error)
    if body is None:
        return False
    message = body.get('error')
    expected = (f"papyrus call '{script}.{function}' was dispatched but did not complete within {timeout}ms "
                "(latent call or VM stalled?); it may still run, so check its effect before calling again")
    return isinstance(message, str) and (message == expected or message.startswith(expected + '; omitted args filled: '))


def abandoned_inspect_timeout(args, error):
    """Recognize an explicit before-start cancellation for a direct scene read."""
    return args in ({'kind': 'state'}, {'kind': 'scene'}) and _abandoned_timeout(
        provider_timeout_body('inspect', error), startup_snapshot=False, main_menu_read=False)


def graceful_exit_summary(state):
    record = state.get('gracefulGameExit')
    if not state.get('game') or not isinstance(record, dict) or record.get('game') != state['game']:
        return None
    route = record.get('command')
    if route not in ('qqq', 'window-close', 'menu-main-quit'):
        return None
    acknowledgement = record.get('requestAcknowledgement')
    attempted = record.get('requestAttempted') is True
    queued = (attempted and route == 'qqq' and isinstance(acknowledgement, dict)
              and acknowledgement.get('command') == 'qqq' and acknowledgement.get('queued') is True)
    gone = record.get('observedGone')
    observation = None
    start, deadline, end = (record.get(key) for key in ('startedMonotonic', 'deadlineMonotonic', 'waitFinishedMonotonic'))
    max_grace = 45 if route == 'menu-main-quit' else 30
    if (type(gone) is bool and all(type(value) in (int, float) and 0 <= value < 2**53 for value in (start, deadline, end))
            and start < deadline <= start + max_grace and end >= start):
        grace = record.get('graceSeconds')
        if (type(grace) not in (int, float) or not 0 < grace <= max_grace or start + grace != deadline):
            grace = max_grace if deadline == start + max_grace else deadline - start
        observation = {'elapsedSeconds': end - start, 'graceSeconds': grace,
                       'processGoneByDeadline': gone and end <= deadline}
    return {'route': route, 'requestAttempted': attempted, 'queueAcknowledged': True if queued else None,
            'observedGone': gone if type(gone) is bool else None, 'waitObservation': observation}


def first_exit_epoch(termination):
    if termination is not None:
        try:
            first = datetime.fromisoformat(termination.get('firstExitObservedAtUtc'))
            last = datetime.fromisoformat(termination.get('observedAtUtc'))
            if first.tzinfo is not None and last.tzinfo is not None and first <= last:
                return first.timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return None


def bridge_launch_key(boot, record):
    if isinstance(boot, str) and boot and isinstance(record, str) and record.startswith(boot + ':'):
        return boot, record
    return None


def bridge_game_observation(row, phase, launches, game, first_exit_at):
    """Project the recorded Bridge state independently of the native exit result."""
    observation = row.get('observation')
    if not isinstance(game, dict) or not isinstance(observation, dict) or observation.get('game') != game:
        return None
    operation = observation.get('operation')
    if not isinstance(operation, dict) or operation.get('route') != '/run':
        return None
    boot, record = observation.get('serverBootId'), operation.get('id')
    launch = operation.get('launch')
    if (bridge_launch_key(boot, record) not in launches or operation.get('serverBootId') != boot
            or not isinstance(launch, dict) or launch.get('operationRecordId') != record):
        return None
    children = launch.get('gameChildren')
    if not isinstance(children, list) or not isinstance(game.get('path'), str):
        return None
    matches = [child for child in children if isinstance(child, dict)
               and type(child.get('pid')) is int and child['pid'] == game.get('pid')
               and type(child.get('creationTime')) is int and child['creationTime'] == game.get('birth')
               and isinstance(child.get('path'), str) and ntpath.normcase(child['path']) == ntpath.normcase(game['path'])]
    if len(matches) != 1:
        return None
    child = matches[0]
    status, code = launch.get('gameExitStatus'), launch.get('gameExit')
    if status == 'observed':
        if (len(children) != 1 or child.get('alive') is not False or launch.get('gameAlive') is not False
                or type(code) is not int or not 0 <= code <= 0xffffffff
                or type(child.get('exit')) is not int or child['exit'] != code):
            return None
    elif status == 'running':
        if (child.get('alive') is not True or launch.get('gameAlive') is not True
                or child.get('exit') is not None or code is not None):
            return None
    elif status != 'unknown' or code is not None:
        return None
    op_state, terminal = operation.get('state'), operation.get('terminal')
    if op_state not in ('accepted', 'running', 'succeeded', 'refused', 'failed') or type(terminal) is not bool:
        return None
    at = row.get('at')
    offset = None
    if first_exit_at is not None and type(at) in (int, float) and 0 <= at < 2**53:
        offset = round(1000 * (at - first_exit_at))
    return {'phase': phase, 'operationState': op_state, 'operationTerminal': terminal,
            'gameExitStatus': status, 'gameExitCode': code, 'msFromFirstNativeExitObservation': offset}


def _record_vfs_refusal(records, operation, line, source_line):
    if not isinstance(operation, str) or not 0 < len(operation) <= 128:
        return
    if operation in records:
        records[operation] = None
        return
    records[operation] = None
    try:
        row = _decode(source_line)
        at = row['at']
        if type(at) in (int, float) and 0 < at < 2**53:
            proof = {key: value for key, value in row.items() if key not in ('at', 'kind', 'scenarioStep')}
            records[operation] = (line, at, digest(proof))
    except (KeyError, TypeError, ValueError, RecursionError):
        pass


def read_steps(path, *, game=None, first_exit_at=None, vfs_refusals=None):
    """Summarize the retained tool log without copying arguments or response bodies."""
    phases = []
    failures = []
    errors = Counter()
    malformed = 0
    bridge_requests = 0
    bridge_starts = 0
    bridge_launches = set()
    bridge_observations = []
    window_close = []
    console_quit = {'acknowledged': 0, 'notQueued': 0, 'unknown': 0}
    task_queue = {'waitingObservations': 0, 'readyObservations': 0, 'recoveredWaits': 0}
    waiting_for_queue = False
    abandoned_reads = Counter()
    gateway_requests = Counter()
    resolved_gateways = set()
    dispatched_timeouts = 0
    direct_abandonments = 0
    driver_counts = Counter()
    driver_publications = {}
    driver_acknowledgements = {}
    sampling_windows = []
    scenario_gates = []
    wait_outcomes = []
    hit_outcomes = []
    attack_observations = []
    capability_checks = []
    native_refusals = Counter()
    provider_refusals = []
    observer_availability = Counter()
    observer_references = Counter()
    capture_receipts = []
    capture_operation_intervals = []
    collection_events = []
    try:
        with path.open(encoding='utf-8') as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    malformed += 1
                    continue
                if not isinstance(row, dict):
                    malformed += 1
                    continue
                kind = row.get('kind')
                phase = phases[-1] if phases else None
                request_id = row.get('clientRequestId')
                correlation = (phase, row.get('tool'), request_id) if isinstance(request_id, str) and request_id else None
                if kind == 'phase' and isinstance(row.get('name'), str):
                    phases.append(row['name'])
                    waiting_for_queue = False
                if kind in COLLECTION_EVENTS:
                    collection_events.append(collection_event(row, phase, line_number))
                if kind in ('exception', 'execution-blocked'):
                    exception_type = row.get('exceptionType')
                    failures.append({
                        'phase': phase,
                        'disposition': 'blocked' if kind == 'execution-blocked' else 'failed',
                        'exceptionType': exception_type if isinstance(exception_type, str)
                        and exception_type.isidentifier() else None,
                    })
                if kind == 'task-queue-not-ready':
                    task_queue['waitingObservations'] += 1
                    waiting_for_queue = True
                if kind == 'task-queue-ready':
                    task_queue['readyObservations'] += 1
                    task_queue['recoveredWaits'] += int(waiting_for_queue)
                    waiting_for_queue = False
                if kind == 'common-readiness-abandoned-read' and isinstance(row.get('tool'), str):
                    abandoned_reads[(phase, row['tool'])] += 1
                    if correlation in gateway_requests:
                        resolved_gateways.add(correlation)
                if kind == 'tool-error' and isinstance(row.get('tool'), str):
                    error = row.get('error')
                    http = HTTP_ERROR.match(error) if isinstance(error, str) else None
                    status = int(http.group(1)) if http else None
                    errors[(phase, row['tool'], status)] += 1
                    if status in (502, 503, 504) and http.group(2) in (None, row['tool']):
                        if row['tool'] == 'papyrus' and dispatched_papyrus_timeout(row.get('args'), error):
                            dispatched_timeouts += 1
                        elif row['tool'] == 'inspect' and abandoned_inspect_timeout(row.get('args'), error):
                            direct_abandonments += 1
                        else:
                            # Only requests without their own disposition can be resolved by a later decision.
                            gateway_requests[correlation] += 1
                if kind == 'mo2-launch' and isinstance(row.get('result'), dict):
                    bridge_requests += 1
                    response = row['result']
                    if response.get('started') is True and response.get('applied') is not False:
                        bridge_starts += 1
                        key = bridge_launch_key(response.get('serverBootId'), response.get('operationRecordId'))
                        if key is not None:
                            bridge_launches.add(key)
                if kind in ('mo2-bridge-observation', 'private-vr-bridge-observation'):
                    observation = bridge_game_observation(row, phase, bridge_launches, game, first_exit_at)
                    if observation is not None:
                        bridge_observations.append(observation)
                if kind == 'skse-predispatch-vfs-refused' and vfs_refusals is not None:
                    _record_vfs_refusal(vfs_refusals, row.get('operationId'), line_number, line)
                if kind == 'driver':
                    record_driver(row, phase, driver_counts, driver_publications, driver_acknowledgements)
                if kind == 'native-sampling-window':
                    window = native_sampling_window(row, phase)
                    if window is not None:
                        sampling_windows.append(window)
                if kind == 'scenario-gate':
                    gate = scenario_gate(row, phase)
                    if gate is not None:
                        scenario_gates.append(gate)
                if kind == 'game-wait-outcome':
                    outcome = game_wait_outcome(row, phase)
                    if outcome is not None:
                        wait_outcomes.append(outcome)
                if kind in ('engine-hit-verified', 'engine-hit-unavailable'):
                    outcome = engine_hit_outcome(row, phase)
                    if outcome is not None:
                        hit_outcomes.append(outcome)
                if kind == 'se-attack-observation':
                    observation = se_attack_observation(row, phase, line_number)
                    if observation is not None:
                        attack_observations.append(observation)
                if kind in ('devbench-capability', 'tool-error'):
                    capability = devbench_capability_check(row, phase)
                    if capability is not None:
                        capability_checks.append(capability)
                if kind == 'tool' and row.get('tool') in ('papyrus', 'inspect'):
                    response = _reported_refusal(row, line, phase, line_number)
                    if response is not None:
                        refusal, versioned = response
                        if refusal['tool'] == 'papyrus':
                            native_refusals[phase, refusal['script'], refusal['function'], refusal['reasonCode']] += 1
                        if versioned:
                            provider_refusals.append(refusal)
                if kind == 'tool' and row.get('tool') == 'inspect':
                    world_observer_availability(row, phase, observer_availability, observer_references)
                if kind == 'tool' and row.get('tool') == 'capture':
                    captured = capture_receipt(row, phase)
                    if captured is not None:
                        capture_receipts.append(captured)
                if kind in ('tool', 'tool-error') and row.get('tool') == 'capture':
                    interval = capture_operation_interval(row, phase)
                    if interval is not None:
                        capture_operation_intervals.append(interval)
                if (phase == 'stop-and-restore' and kind in ('tool', 'tool-error')
                        and row.get('tool') == 'console'
                        and row.get('args') == {'action': 'exec', 'command': 'qqq'}):
                    result = row.get('result')
                    queued = None
                    if (kind == 'tool' and isinstance(result, dict) and result.get('command') == 'qqq'
                            and not (result.get('error') or result.get('isError'))):
                        queued = result.get('queued')
                    disposition = 'acknowledged' if queued is True else 'notQueued' if queued is False else 'unknown'
                    console_quit[disposition] += 1
                if kind == 'owned-game-window-close' and type(row.get('requested')) is bool and type(row.get('accepted')) is bool:
                    window_close.append({'requested': row['requested'], 'accepted': row['accepted']})
    except (OSError, UnicodeError):
        return {'available': False, 'phases': [], 'failures': None, 'toolErrors': [], 'bridgeLaunchRequests': None,
                'bridgeStartAcknowledgements': None, 'ownedGameWindowClose': None, 'malformedRows': None,
                'bridgeGameObservations': None, 'shutdownConsoleRequests': None,
                'taskQueue': None, 'abandonedStartupReads': None, 'gatewayDispositions': None,
                'driver': None, 'driverAcknowledgementTiming': None, 'nativeSamplingWindows': None,
                'scenarioGates': None, 'gameWaitOutcomes': None, 'engineHitOutcomes': None, 'seAttackObservations': None,
                'devbenchCapabilities': None, 'nativePapyrusRefusals': None, 'providerRefusals': None,
                'worldObserverAvailability': None, 'worldObserverReference3D': None, 'captureReceipts': None,
                'captureOperationIntervals': None, 'collectionEvents': None}
    joined = sum(gateway_requests[key] == 1 for key in resolved_gateways if key is not None)
    driver_timing = {}
    for command, writes in driver_publications.items():
        if len(writes) != 1:
            for phase, _, _ in writes:
                driver_counts[phase, 'uncorrelated'] += 1
            continue
        phase = writes[0][0]
        if command not in driver_acknowledgements:
            driver_counts[phase, 'acknowledgement-unobserved'] += 1
            continue
        driver_counts[phase, 'acknowledged'] += 1
        timing = driver_acknowledgements[command]
        if timing is not None:
            exact_sequence, delay = timing
            driver_timing.setdefault((phase, exact_sequence), []).append(delay)
    return {'available': True, 'phases': phases, 'failures': failures,
            'toolErrors': [{'phase': phase, 'tool': tool, 'httpStatus': status, 'count': count}
                           for (phase, tool, status), count in errors.items()],
            'taskQueue': task_queue,
            'abandonedStartupReads': [{'phase': phase, 'tool': tool, 'count': count}
                                      for (phase, tool), count in abandoned_reads.items()],
            'gatewayDispositions': {'abandonedBeforeStart': direct_abandonments + joined,
                                    'dispatchedCompletionUnknown': dispatched_timeouts,
                                    'unresolved': sum(gateway_requests.values()) - joined},
            'driver': [{'phase': phase, 'operation': operation, 'count': count}
                       for (phase, operation), count in driver_counts.items()],
            'driverAcknowledgementTiming': [{'phase': phase, 'exactSequence': exact, 'samples': len(delays),
                                            'minMs': min(delays), 'maxMs': max(delays)}
                                           for (phase, exact), delays in driver_timing.items()],
            'nativeSamplingWindows': sampling_windows,
            'scenarioGates': scenario_gates,
            'gameWaitOutcomes': wait_outcomes,
            'engineHitOutcomes': hit_outcomes,
            'seAttackObservations': attack_observations,
            'devbenchCapabilities': capability_checks,
            'nativePapyrusRefusals': [{'phase': phase, 'script': script, 'function': function,
                                      'reasonCode': reason, 'count': count}
                                     for (phase, script, function, reason), count in native_refusals.items()],
            'providerRefusals': provider_refusals,
            'worldObserverAvailability': [
                {'phase': phase, 'domain': domain, 'status': status, 'requested': requested, 'count': count}
                for (phase, domain, status, requested), count in observer_availability.items()],
            'worldObserverReference3D': [
                {'phase': phase, 'reference': reference, 'loaded3D': present, 'count': count}
                for (phase, reference, present), count in observer_references.items()],
            'captureReceipts': capture_receipts,
            'captureOperationIntervals': capture_operation_intervals,
            'collectionEvents': collection_events,
            'bridgeLaunchRequests': bridge_requests, 'bridgeStartAcknowledgements': bridge_starts,
            'bridgeGameObservations': bridge_observations,
            'shutdownConsoleRequests': console_quit,
            'ownedGameWindowClose': window_close, 'malformedRows': malformed}


def vr_startup_summary(state, vfs_refusals=None):
    admission, dispatch = state.get('vrStartupAdmission'), state.get('vrSkseDispatch')
    if not isinstance(admission, dict) and not isinstance(dispatch, dict) and not (
            state.get('preflight', {}).get('vrStartup') and state.get('launchIntents', {}).get('vr')):
        return None
    proof = admission.get('proof', {}) if isinstance(admission, dict) else {}
    outcome = dispatch.get('outcome') if isinstance(dispatch, dict) else None
    hardware = state.get('driverBackend') == 'hardware'
    hardware_summary = {}
    if hardware:
        from .vr_hardware import review
        hardware_summary = review(state)
    return {'roomProofRecorded': not hardware and isinstance(proof, dict) and proof.get('calibrationState') == 201,
            **hardware_summary,
            'skseDispatch': outcome if outcome in ('unknown', 'not-sent', 'response-observed', 'operation-readback') else 'not-reserved',
            'gameplayReady': state.get('gameplayBootstrap', {}).get('completed') is True,
            **_predispatch_fields(state, dispatch, vfs_refusals)}


def _vfs_refusal_summary(state, dispatch, target, reservation, recorded):
    from .launch_vfs import require_refusal

    proof = dispatch.get('prelaunchVfsRefusal')
    operation = target.get('operationId')
    evidence = (recorded or {}).get(operation) if isinstance(operation, str) else None
    context = target.get('context')
    if (dispatch.get('outcome') != 'not-sent' or dispatch.get('predispatchRefusal') != 'bridge-vfs'
            or 'prelaunchVfs' in dispatch or not isinstance(proof, dict) or evidence is None
            or not isinstance(context, dict)
            or any(context.get(key) != reservation.get(key) for key in ('serverBootId', 'instanceId', 'profile'))
            or not isinstance(reservation.get('manager'), dict) or target.get('manager') != reservation['manager']):
        return None
    line, at, checksum = evidence
    try:
        if digest(proof) != checksum or not proof['observedAt'] <= at:
            return None
        conflict_rows = require_refusal(proof, state=state, target=target)
    except (KeyError, TypeError, ValueError, RecursionError):
        return None
    if not conflict_rows:
        return None
    conflicts = [{key: row[key] for key in ('path', 'winner', 'sha256', 'archive') if row[key] is not None}
                 for row in conflict_rows]
    return {'reasonCode': 'required-vfs-path-present', 'operationId': proof['operationId'],
            'sourceLine': line, 'conflicts': conflicts}


def _predispatch_fields(state, dispatch, vfs_refusals=None):
    fields = {}
    if isinstance(dispatch, dict):
        if isinstance(dispatch.get('prelaunchTarget'), dict):
            fields['bridgeTargetVerified'] = True
        if dispatch.get('prelaunchVfsRequired') is True:
            from .launch_vfs import require_proof

            fields.update(bridgeVfsRequired=True, bridgeVfsVerified=False)
            proof, target = dispatch.get('prelaunchVfs'), dispatch.get('prelaunchTarget')
            reservation = dispatch.get('correlation')
            if (isinstance(target, dict) and isinstance(reservation, dict)
                    and target.get('operationId') == reservation.get('operationId')
                    and target.get('runId') == reservation.get('callerRunId')):
                if 'prelaunchVfsRefusal' in dispatch:
                    refusal = _vfs_refusal_summary(state, dispatch, target, reservation, vfs_refusals)
                    if refusal is not None:
                        fields['bridgeVfsRefusal'] = refusal
                elif isinstance(proof, dict):
                    try:
                        require_proof(proof, state=state, target=target)
                    except (KeyError, TypeError, ValueError):
                        pass
                    else:
                        fields.update(bridgeVfsVerified=True, bridgeVfsFileCount=len(proof['entries']))
                        if 'pluginOrder' in proof:
                            fields['bridgePluginOrderVerified'] = True
        cause = dispatch.get('predispatchRefusal')
        if dispatch.get('outcome') == 'not-sent' and cause in (
                'ownership', 'bridge-target', 'bridge-environment', 'bridge-vfs', 'steamvr-room', 'deadline', 'transport-admission'):
            fields['skseDispatchRefusal'] = cause
    return fields


def _startup_frames(startup):
    frames = [sample.get('frame') for sample in startup.get('healthSamples', []) if isinstance(sample, dict)]
    if len(frames) == 2 and all(type(frame) is int for frame in frames) and 0 <= frames[0] < frames[1]:
        return frames
    return None


def process_startup_summary(state, vfs_refusals=None):
    lineage = state.get('launchLineage') or {}
    startup = state.get('devbenchStartup') or {}
    failed = state.get('devbenchStartupFailure') or {}
    deferred = state.get('startupRecoveryUncertainty') or {}
    se = state.get('configuration', {}).get('game_edition') == 'se'
    dispatch = state.get('seSkseDispatch') or {}
    if not (lineage or startup or failed or deferred or dispatch):
        return None
    status = lineage.get('status') if lineage.get('runId') == state.get('id') else None
    summary = {'seProcessBinding' if se else 'vrProcessBinding': status if status in ('recorded', 'admitted') else None,
            'devbenchFrames': _startup_frames(startup),
            'devbenchFailedPolls': failed.get('polls'),
            'restorationDeferred': deferred.get('restorationDeferred') is True,
            'gameplayReady': state.get('gameplayBootstrap', {}).get('completed') is True}
    if failed.get('boundary'):
        summary['devbenchFailureBoundary'] = failed['boundary']
        if 'logs' in failed:
            summary['startupLogs'] = failed['logs']
    if se:
        summary['skseDispatch'] = dispatch.get('outcome')
        summary.update(_predispatch_fields(state, dispatch, vfs_refusals))
    if state.get('launchReadbackRecovery'):
        recovery = state['launchReadbackRecovery']
        summary['shutdownReadback'] = {name: recovery[name] for name in ('outcome', 'restartOrdinal') if name in recovery}
    return summary


def restart_summaries(state, vfs_refusals=None):
    deferred = (state.get('startupRecoveryUncertainty') or {}).get('restartOrdinal')
    binding = 'seProcessBinding' if state.get('configuration', {}).get('game_edition') == 'se' else 'vrProcessBinding'
    output = []
    for record in state.get('gameRestartHistory', []):
        ordinal = record.get('ordinal')
        lineage = record.get('launchLineage') or {}
        status = lineage.get('status') if lineage.get('runId') == state.get('id') else None
        load = record.get('loadTransition') or {}
        dispatch = record.get('skseDispatch') or {}
        output.append({'ordinal': ordinal, 'stage': record.get('stage'),
                       'skseDispatch': dispatch.get('outcome'),
                       binding: status if status in ('recorded', 'admitted') else None,
                       'devbenchFrames': _startup_frames(record.get('devbenchStartup') or {}),
                       'restorationDeferred': deferred is not None and ordinal == deferred,
                       'gameplayReady': record.get('completed') is True and load.get('completed') is True,
                       **_predispatch_fields(state, dispatch, vfs_refusals)})
    return output


def profile_startup_summary(state):
    """Describe the recorded admission separately from retention of its supporting files."""
    record = state.get('rootBuilderPassive')
    if not isinstance(record, dict):
        return None
    decision = record.get('profileStartup')
    decision = decision if isinstance(decision, dict) else {}
    observation = record.get('postBootProfileChange')
    observation = observation if isinstance(observation, dict) else {}
    verification = decision.get('verification')
    if not isinstance(verification, str) or not PROFILE_VERIFICATION.fullmatch(verification):
        if not observation:
            return None
        verification = 'unclassified'
    result = {'verification': verification, 'recording': 'unavailable'}
    for key in ('coldModlistSha256', 'postBootModlistSha256'):
        digest = decision.get(key, observation.get(key))
        if isinstance(digest, str) and SHA256.fullmatch(digest):
            result[key] = digest
    changed = decision.get('changedOrderFiles')
    if isinstance(changed, list):
        result['changedOrderFiles'] = [name for name in PROFILE_ORDER_FILES if name in changed]
    proof = record.get('effectiveSettingsProof')
    if verification in ('accepted-disabled-registrations', 'accepted-official-registrations') and isinstance(proof, dict):
        for key in ('registeredDisabledMods', 'registeredOfficialMods'):
            names = proof.get(key)
            if isinstance(names, list):
                result[key] = [name[:256] for name in names[:16] if isinstance(name, str)]
    if observation:
        captured = observation.get('files')
        captured = captured if isinstance(captured, dict) else {}
        files = {}
        for name in PROFILE_BOOT_FILES:
            entry = captured.get(name)
            digest = entry.get('sha256') if isinstance(entry, dict) else None
            if isinstance(digest, str) and SHA256.fullmatch(digest):
                files[name] = digest
        result['postBootFileSha256'] = files
        missing = observation.get('absentFiles')
        absent = [name for name in PROFILE_ORDER_FILES if name in missing] if isinstance(missing, list) else []
        if absent:
            result['absentOrderFiles'] = absent
        errors = observation.get('errors')
        complete = (isinstance(errors, dict) and not errors and
                    len(files) + len(absent) == len(PROFILE_BOOT_FILES) and not files.keys() & set(absent))
        result['recording'] = 'complete' if complete else 'incomplete'
        if isinstance(errors, dict) and errors:
            result['recordingErrors'] = [name for name in (*PROFILE_BOOT_FILES, 'modlistDelta') if name in errors]
        delta = observation.get('modlistDelta')
        if isinstance(delta, dict):
            result['modlistDelta'] = {key: delta[key] for key in ('exactAppendBytes', 'addedRowCount', 'addedUnmanagedRowCount')
                                      if type(delta.get(key)) is int and delta[key] >= 0}
            if type(delta.get('originalRowsUnchanged')) is bool:
                result['modlistDelta']['originalRowsUnchanged'] = delta['originalRowsUnchanged']
            rows = delta.get('addedRows')
            if isinstance(rows, list):
                result['modlistDelta']['addedRows'] = [
                    {'marker': row['marker'], 'name': row['name'][:256]} for row in rows[:16]
                    if isinstance(row, dict) and row.get('marker') in ('+', '-', '*') and isinstance(row.get('name'), str)]
    return result


def summarize(state, steps_path):
    """Keep scenario, OS exit and restoration facts visible in one terminal review."""
    game = state.get('game')
    observations = state.get('gameProcessObservations')
    termination = terminal_exit_observation(observations, game)
    first_exit = first_exit_observation(observations, game)
    vfs_refusals = {}
    log = read_steps(Path(steps_path), game=game, first_exit_at=first_exit_epoch(termination),
                     vfs_refusals=vfs_refusals)
    collected_faults = collected_game_faults(state, Path(steps_path).parent, termination)
    check_rows = [row for row in (state.get('checks') or ())
                  if isinstance(row, dict) and isinstance(row.get('result'), str)]
    checks = Counter(row['result'] for row in check_rows)
    failed_checks = [row['name'] for row in check_rows if row['result'] == 'failed'
                     and isinstance(row.get('name'), str) and row['name']]
    failed_assertions = [row['name'] for row in check_rows if row['result'] == 'failed'
                         and row.get('failureKind') in ASSERTION_FAILURES
                         and isinstance(row.get('name'), str) and row['name']]
    collection = state.get('collectionComplete')
    restored = state.get('restored')
    improvements = []
    if termination is not None and termination['exitCode'] != 0:
        improvements.append({'area': 'shutdown', 'trigger': 'verified-nonzero-exit',
                             'suggestion': 'Report the scenario and the exact native exit separately.'})
    if log['available'] and log['gatewayDispositions']['unresolved']:
        improvements.append({'area': 'transport', 'trigger': 'gateway-tool-error',
                             'suggestion': 'Correlate each gateway error with the specific request disposition.'})
    if log['available'] and log['gatewayDispositions']['dispatchedCompletionUnknown']:
        improvements.append({'area': 'transport', 'trigger': 'dispatched-tool-completion-unknown',
                             'suggestion': 'Preserve the dispatched attempt and verify its effect independently.'})
    if log['available'] and log['bridgeLaunchRequests'] > log['bridgeStartAcknowledgements']:
        improvements.append({'area': 'launch', 'trigger': 'bridge-did-not-confirm-start',
                             'suggestion': 'Correlate the Bridge request, selected profile and actual process start.'})
    if log['available'] and log['malformedRows']:
        improvements.append({'area': 'evidence', 'trigger': 'malformed-log-row',
                             'suggestion': 'Check the steps log writer and retain the incomplete raw log.'})
    if log['nativePapyrusRefusals']:
        improvements.append({'area': 'native-provider', 'trigger': 'typed-papyrus-refusal',
                             'suggestion': 'Use the provider reason code when diagnosing the failed scenario phase.'})
    if any(row['tool'] == 'inspect' for row in log['providerRefusals'] or []):
        improvements.append({'area': 'native-provider', 'trigger': 'typed-inspect-refusal',
                             'suggestion': 'Use the original inspect reply and provider reason code to diagnose the observation.'})
    if any(row['outcome'] != 'schema-compatible' for row in log['devbenchCapabilities'] or []):
        improvements.append({'area': 'native-provider', 'trigger': 'devbench-capability-unverified',
                             'suggestion': 'Compare the owning DevBench build and its registered request schema.'})
    inventory_equipment = state.get('inventoryEquipmentCapability')
    if isinstance(inventory_equipment, dict):
        log['inventoryEquipmentCapability'] = inventory_equipment
    if log['available'] and any(not row['meetsDeclaredTiming'] for row in log['nativeSamplingWindows']):
        improvements.append({'area': 'sampling', 'trigger': 'declared-native-window-timing-missed',
                             'suggestion': 'Use the source-clock span and largest gap to review sampling cadence.'})
    if collection is False or restored is False:
        improvements.append({'area': 'recovery', 'trigger': 'incomplete-collection-or-restoration',
                             'suggestion': 'Retain the original snapshot and identify the failing cleanup stage.'})
    profile_startup = profile_startup_summary(state)
    review = {
        'schemaVersion': 1, 'runId': state.get('id'),
        'gameEdition': state.get('configuration', {}).get('game_edition', 'vr'),
        'result': state.get('result'), 'scenarioResult': state.get('scenarioResult'),
        'gameIdentityRecorded': bool(state.get('game')), 'checks': dict(checks),
        'failedChecks': failed_checks, 'failedAssertions': failed_assertions,
        'nativeExit': None if termination is None else {
            'code': termination['exitCode'], 'hex': termination['exitCodeHex'],
            'stage': termination.get('stage'),
        }, 'gracefulExit': graceful_exit_summary(state), 'vrStartup': vr_startup_summary(state, vfs_refusals),
        'processStartup': process_startup_summary(state, vfs_refusals),
        'processRestarts': restart_summaries(state, vfs_refusals),
        'windowsFault': state.get('windowsFault'),
        'collectedGameFaults': collected_faults,
        'outcomes': project_outcomes(state, termination, first_exit, collected_faults),
        'collectionComplete': collection, 'restored': restored,
        'execution': log, 'improvementCandidates': improvements,
    }
    if profile_startup is not None:
        review['profileStartup'] = profile_startup
    return review


def review_directory(directory, *, query_windows_fault=False):
    directory = Path(directory)
    state = json.loads((directory / 'state.json').read_bytes())
    if query_windows_fault:
        from .windows_fault import capture_windows_fault
        state['windowsFault'] = capture_windows_fault(state)
    return summarize(state, directory / 'steps.jsonl')


def main(args):
    from argparse import ArgumentParser
    parser = ArgumentParser(prog='python -m skyrim_autotest.run_review')
    parser.add_argument('directory')
    parser.add_argument('--query-windows-fault', action='store_true')
    options = parser.parse_args(args[1:])
    print(json.dumps(review_directory(options.directory, query_windows_fault=options.query_windows_fault), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
