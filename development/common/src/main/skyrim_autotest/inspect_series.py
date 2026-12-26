"""Schedule independent owned inspect snapshots and evaluate declared comparisons."""
import time

from .storage import atomic_json
from . import inspect_extension
from .interactive_bindings import child_deadline
from .platform_client import PlatformClient
from .scenario_evidence import ObservationUnavailable
from .semantic_companion import canonical_hash as digest
from .semantic_companion import field, json_equal, result_type
from .scenarios import first_unsatisfied


def reserve(export):
    # The ordinary snapshot reserves 50ms beyond the provider-declared minimum.
    return export['inputSchema']['properties']['timeoutMs']['minimum'] / 1000 + .05


MATCHED_ASSERTION = {'path': 'result.convergence.status', 'equals': 'matched'}


def subject_witness(step):
    """Bind typed native result identities to the frozen subject request."""
    args = step['args']
    if step.get('poll') is not True and 'subjectSampling' not in args:
        return None
    policy = args.get('subjectSampling')
    if (type(policy) is not dict or set(policy) != {'samples', 'intervalSeconds', 'identityPaths'}
            or 'sampling' in args or 'requireEvidence' in step or 'effectWitness' in args):
        raise ValueError('Extension calls are single-attempt steps without an explicit subject polling policy')
    identity = policy['identityPaths']
    request = args['request']
    if (type(identity) is not dict or not identity or not _valid_paths(list(identity))
            or any(type(key) is not str or key not in request or type(request[key]) not in (int, str)
                   or request[key] == '' for key in identity.values())):
        raise ValueError('Subject sampling identity must bind typed result paths to exact request fields')
    paths = sorted(identity)
    return {'identityPaths': paths, 'requireEvidence': [
        {'path': path, 'equals': request[identity[path]]} for path in paths]}


def sampling_for_step(step):
    """Keep the compiled step intact and bind its polling to one owned series."""
    args = step['args']
    witness = subject_witness(step)
    if step.get('poll') is not True:
        return args.get('sampling')
    policy = args['subjectSampling']
    rules = []
    for rule in step.get('assert', ()):
        path = rule.get('path', '')
        if type(path) is not str or not path.startswith('result.'):
            raise ValueError('Subject sampling assertions must refer to typed extension result paths')
        rules.append({**rule, 'path': path.removeprefix('result.')})
    return {'samples': policy['samples'], 'intervalSeconds': policy['intervalSeconds'],
            'until': {'assert': rules, 'identityPaths': witness['identityPaths'], 'consecutiveSamples': 1},
            'witness': witness}


def subject_failure(reply, step):
    """Evaluate unchanged mapped assertions on the series' accepted terminal sample."""
    try:
        series = reply['result']
        convergence = series['convergence']
        samples = series['samples']
        if series['complete'] is True:
            failure = first_unsatisfied({'result': samples[-1]['result']}, step['assert'])
            if convergence['status'] == 'matched' and convergence['matchedAtSample'] == len(samples):
                return failure
            if convergence['status'] == 'exhausted' and failure is not None:
                return failure
    except (KeyError, IndexError, TypeError):
        pass
    return 'evidence_unavailable', MATCHED_ASSERTION['path']


def require_sample_module_digest(marker, expected_digest):
    """Replay the required image fence against the admitted module subset."""
    field = 'requiredModuleImagesSha256'
    if expected_digest is None:
        if field in marker:
            raise ValueError('Inspect series sample includes undeclared required module evidence')
        return {}
    if marker.get(field) != expected_digest:
        raise ValueError('Inspect series sample lacks its admitted required module digest')
    return {field: expected_digest}


def validate(sampling, timeout, reserve_seconds=0, *, result_types=None):
    required = {'samples', 'intervalSeconds'}
    if (type(sampling) is not dict or not required <= sampling.keys()
            or sampling.keys() - required - {'until', 'witness'}):
        raise ValueError('Extension sampling requires samples, intervalSeconds and optional until or witness')
    count, interval = sampling['samples'], sampling['intervalSeconds']
    if type(count) is not int or not 2 <= count <= 64 or type(interval) not in (int, float) or not .2 <= interval <= 5:
        raise ValueError('Extension sampling requires 2..64 samples and a .2..5 second interval')
    if type(timeout) not in (int, float) or not (count - 1) * interval + reserve_seconds < timeout <= 180:
        raise ValueError('Extension sampling requires an explicit timeout covering the schedule and provider minimum')
    if 'until' in sampling:
        _validate_until(sampling['until'], count, result_types)
    if 'witness' in sampling:
        validate_witness(sampling['witness'], result_types)


def validate_witness(witness, result_types):
    if type(witness) is not dict or set(witness) != {'identityPaths', 'requireEvidence'}:
        raise ValueError('Extension sample witness requires identityPaths and requireEvidence')
    paths, rules = witness['identityPaths'], witness['requireEvidence']
    if not _valid_paths(paths) or type(rules) is not list or len(rules) > 16 or not (paths or rules):
        raise ValueError('Extension sample witness needs a bound on observation or identity')
    _check_identity_types(paths, result_types)
    _validate_comparisons(rules, result_types)


def _validate_until(until, count, result_types):
    if type(until) is not dict or set(until) != {'assert', 'identityPaths', 'consecutiveSamples'}:
        raise ValueError('Extension sampling until requires assert, identityPaths and consecutiveSamples')
    rules, paths, streak = until['assert'], until['identityPaths'], until['consecutiveSamples']
    if (type(rules) is not list or not 1 <= len(rules) <= 16 or not _valid_paths(paths)
            or type(streak) is not int or not 1 <= streak <= count):
        raise ValueError('Extension sampling until has invalid comparisons, identity paths or streak length')
    _check_identity_types(paths, result_types)
    _validate_comparisons(rules, result_types)


def _valid_paths(paths):
    return (type(paths) is list and len(paths) <= 8
            and all(inspect_extension._name(path, inspect_extension._PATH, 256) for path in paths)
            and len(set(paths)) == len(paths))


def _check_identity_types(paths, result_types):
    if result_types is not None and any(result_types.get(path) not in ('integer', 'string') for path in paths):
        raise ValueError('Extension sample identity paths require declared string or integer result types')


def _validate_comparisons(rules, result_types):
    for rule in rules:
        if type(rule) is not dict or len(rule) != 2 or not inspect_extension._name(
                rule.get('path'), inspect_extension._PATH, 256):
            raise ValueError('Extension sample condition requires a typed path and one comparison')
        operator, = rule.keys() - {'path'}
        value = rule[operator]
        kind = result_types.get(rule['path']) if result_types is not None else None
        if operator == 'equals' and (type(value) in (bool, str) or result_type(value, 'number')):
            if result_types is None or (kind in ('boolean', 'integer', 'number', 'string') and result_type(value, kind)):
                continue
        if (operator == 'equals' and type(value) is list
                and (result_types is None or (kind and kind.endswith('[]') and result_type(value, kind)))):
            continue
        if operator == 'exists' and value is True and (result_types is None or kind not in (None, 'null')):
            continue
        if operator in ('min', 'max') and result_type(value, 'number'):
            if result_types is None or kind in ('integer', 'number'):
                continue
        raise ValueError('Extension sample comparison must match a declared result type: ' + rule['path'])


def project_witness(raw, previous, spec):
    """Derive admitted per-sample domains and identity directly from the native reply."""
    unavailable = first_unsatisfied(raw, spec['requireEvidence'])
    if unavailable is not None:
        raise ObservationUnavailable(unavailable[1], 'Extension sample prerequisite was not observed')
    identity = {}
    for path in spec['identityPaths']:
        try:
            value = field(raw, path)
        except (KeyError, IndexError, TypeError, ValueError):
            raise ObservationUnavailable(path, 'Extension sample identity is unavailable') from None
        if type(value) not in (int, str) or value == '':
            raise ObservationUnavailable(path, 'Extension sample identity is unavailable')
        if previous is not None and not json_equal(value, previous['identity'].get(path)):
            raise ObservationUnavailable(path, 'Extension sample subject identity changed')
        identity[path] = value
    conditions = {rule['path']: field(raw, rule['path']) for rule in spec['requireEvidence']}
    return {'identity': identity, 'conditions': conditions}


def _result(samples, complete, until):
    clocks = [row['sample']['clock'] for row in samples]
    result = {'samples': samples, 'count': len(samples), 'complete': complete,
              'producerSpanNs': clocks[-1] - clocks[0] if len(clocks) >= 2 else None,
              'maximumProducerGapNs': max((end - start for start, end in zip(clocks, clocks[1:])), default=None)}
    if until is not None:
        streak = samples[-1]['comparison']['matchingStreak'] if samples else 0
        matched = complete and streak >= until['consecutiveSamples']
        result['convergence'] = {
            'status': ('matched' if matched else 'exhausted') if complete else 'unavailable',
            'requiredConsecutiveSamples': until['consecutiveSamples'], 'matchingStreak': streak,
            'matchedAtSample': len(samples) if matched else None,
        }
    return result


def _compare(raw, samples, until):
    identity = {path: field(raw, path) for path in until['identityPaths']}
    if any(type(value) is str and not value for value in identity.values()):
        raise ValueError('Extension convergence identity is unavailable')
    previous = samples[-1]['comparison'] if samples else None
    if previous is not None and not json_equal(identity, previous['identity']):
        raise ValueError('Extension convergence subject identity changed')
    mismatch = first_unsatisfied(raw, until['assert'])
    if mismatch is not None and mismatch[0] != 'assertion_failed':
        raise ValueError('Extension convergence comparison evidence is unavailable: ' + mismatch[1])
    previous_streak = previous['matchingStreak'] if previous else 0
    streak = previous_streak + 1 if mismatch is None else 0
    return {'identity': identity, 'matchingStreak': streak, 'mismatchPath': mismatch[1] if mismatch else None}


def collect(backend, export, request, admission, sampling, evidence, attempt, world, *,
            check_sample=None, check_modules=None):
    session = backend.s
    expected = evidence['game'], evidence['worldGeneration']
    interval, count = sampling['intervalSeconds'], sampling['samples']
    until, witness = sampling.get('until'), sampling.get('witness')
    reserve_seconds = reserve(export)
    samples = []
    provider = export['provider']
    step = evidence['step']
    sample_number = 1
    stage = 'world_before'
    try:
        if world(backend) != expected:
            raise ValueError('Owned world changed before extension sampling')
        origin = time.monotonic()
        stage = 'schedule'
        if origin + (count - 1) * interval + reserve_seconds >= backend.end:
            raise TimeoutError('Insufficient step time for the remaining inspect schedule')
        for sample_number in range(1, count + 1):
            stage = 'schedule'
            due = origin + (sample_number - 1) * interval
            delay = due - time.monotonic()
            if delay > 0:
                backend.pause(delay)
            if sample_number > 1:
                stage = 'world_before'
                if world(backend) != expected:
                    raise ValueError('Owned world changed before the next inspect sample')
            if check_modules is not None:
                stage = 'required_modules_before'
                modules_before = check_modules('before-sample')
            stage = 'schedule'
            if time.monotonic() >= due + interval or backend.remaining() <= reserve_seconds:
                raise TimeoutError('Inspect sample missed its scheduled slot or safe submission deadline')
            stage = 'snapshot'
            requested_at = time.monotonic_ns()
            raw, cursor = inspect_extension.snapshot(PlatformClient(session, child_deadline(backend.end)),
                                                     export, request, *expected, admission)
            received_at = time.monotonic_ns()
            accepted_evidence = {}
            if check_modules is not None:
                stage = 'required_modules_after'
                modules_after = check_modules('after-sample')
                if modules_before != modules_after:
                    raise ValueError('Required module images changed during an inspect sample')
                accepted_evidence['requiredModuleImagesSha256'] = digest(modules_before)
            stage = 'world_after'
            if world(backend) != expected:
                raise ValueError('Owned world changed during an inspect sample')
            backend.remaining()
            stage = 'producer_clock'
            if samples and cursor['clock'] <= samples[-1]['sample']['clock']:
                raise ValueError('Inspect series requires advancing producer monotonic sample times')
            if witness is not None:
                stage = 'sample_witness'
                previous_witness = samples[-1]['witness'] if samples else None
                accepted_evidence['witness'] = project_witness(raw, previous_witness, witness)
            if check_sample is not None:
                stage = 'effect_witness'
                check_sample(raw, cursor)
            if until is not None:
                stage = 'comparison'
                accepted_evidence['comparison'] = _compare(raw, samples, until)
            if until is not None or witness is not None:
                accepted_evidence['acceptedAtMonotonicNs'] = time.monotonic_ns()
            row = {'result': raw, 'sample': cursor, 'requestedAtMonotonicNs': requested_at,
                   'receivedAtMonotonicNs': received_at, **accepted_evidence}
            samples.append(row)
            session.state.setdefault('testExtensionReadCursors', {})[provider] = cursor
            # Session.tool has already persisted the raw reply. The echoed nonce
            # ties it to this independently validated, ordered acceptance marker.
            stage = 'evidence'
            session.log('test-extension-series-sample', runId=evidence['runId'], step=step, provider=provider,
                        sampleNumber=sample_number, requestNonce=raw['sample']['requestNonce'], sample=cursor,
                        requestedAtMonotonicNs=requested_at, receivedAtMonotonicNs=received_at, **accepted_evidence)
            if until is not None and row['comparison']['matchingStreak'] >= until['consecutiveSamples']:
                break
        stage = 'deadline'
        backend.remaining()
    except MemoryError:
        raise
    except (Exception, KeyboardInterrupt) as error:

        path = session.dir / f'test-extension-series-{step["section"]}-{step["index"]:03d}-partial.json'
        failure = {'stage': stage, 'sampleNumber': sample_number, 'exceptionType': type(error).__name__}
        if isinstance(error, ObservationUnavailable):
            failure.update(kind='evidence_unavailable', assertionPath=error.path)
        try:
            partial = _result(samples, False, until)
            atomic_json(path, {'schemaVersion': 1, 'evidence': evidence, 'sampling': sampling,
                               'result': partial, 'failure': failure})
            attempt.update(status='failed', seriesArtifact=path.name)
            session.save()
            session.log('test-extension-series-failed', step=step, artifact=path.name, **failure,
                        count=partial['count'], maximumProducerGapNs=partial['maximumProducerGapNs'])
        except Exception as evidence_error:
            error.add_note('Could not preserve partial inspect-series evidence: ' + type(evidence_error).__name__)
        raise
    return _result(samples, True, until)
