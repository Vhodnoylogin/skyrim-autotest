"""Schedule independent owned inspect snapshots and evaluate declared comparisons."""
import time

from . import inspect_extension
from .interactive_bindings import child_deadline
from .platform import Backend
from .scenarios import field, first_unsatisfied, json_equal, result_type


def reserve(export):
    # The ordinary snapshot reserves 50ms beyond the provider-declared minimum.
    return export['inputSchema']['properties']['timeoutMs']['minimum'] / 1000 + .05


MATCHED_ASSERTION = {'path': 'result.convergence.status', 'equals': 'matched'}


def validate(sampling, timeout, reserve_seconds=0, *, result_types=None):
    required = {'samples', 'intervalSeconds'}
    if type(sampling) is not dict or not required <= sampling.keys() or sampling.keys() - required - {'until'}:
        raise ValueError('Extension sampling requires samples, intervalSeconds and optional until')
    count, interval = sampling['samples'], sampling['intervalSeconds']
    if type(count) is not int or not 2 <= count <= 64 or type(interval) not in (int, float) or not .2 <= interval <= 5:
        raise ValueError('Extension sampling requires 2..64 samples and a .2..5 second interval')
    if type(timeout) not in (int, float) or not (count - 1) * interval + reserve_seconds < timeout <= 180:
        raise ValueError('Extension sampling requires an explicit timeout covering the schedule and provider minimum')
    if 'until' in sampling:
        _validate_until(sampling['until'], count, result_types)


def _validate_until(until, count, result_types):
    if type(until) is not dict or set(until) != {'assert', 'identityPaths', 'consecutiveSamples'}:
        raise ValueError('Extension sampling until requires assert, identityPaths and consecutiveSamples')
    rules, paths, streak = until['assert'], until['identityPaths'], until['consecutiveSamples']
    if (type(rules) is not list or not 1 <= len(rules) <= 16 or type(paths) is not list or len(paths) > 8
            or any(not inspect_extension._name(path, inspect_extension._PATH, 256) for path in paths)
            or len(set(paths)) != len(paths) or type(streak) is not int or not 1 <= streak <= count):
        raise ValueError('Extension sampling until has invalid comparisons, identity paths or streak length')
    if result_types is not None and any(result_types.get(path) not in ('integer', 'string') for path in paths):
        raise ValueError('Extension convergence identity paths require declared string or integer result types')
    for rule in rules:
        if type(rule) is not dict or len(rule) != 2 or not inspect_extension._name(
                rule.get('path'), inspect_extension._PATH, 256):
            raise ValueError('Extension convergence assertion requires a typed path and one scalar comparison')
        operator, = rule.keys() - {'path'}
        value = rule[operator]
        kind = result_types.get(rule['path']) if result_types is not None else None
        if operator == 'equals' and (type(value) in (bool, str) or result_type(value, 'number')):
            if result_types is None or (kind in ('boolean', 'integer', 'number', 'string') and result_type(value, kind)):
                continue
        if operator in ('min', 'max') and result_type(value, 'number'):
            if result_types is None or kind in ('integer', 'number'):
                continue
        raise ValueError('Extension convergence comparison must match a declared scalar result type')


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


def collect(backend, export, request, admission, sampling, evidence, attempt, world, *, check_sample=None):
    session = backend.s
    expected = evidence['game'], evidence['worldGeneration']
    interval, count = sampling['intervalSeconds'], sampling['samples']
    until = sampling.get('until')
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
            stage = 'schedule'
            if time.monotonic() >= due + interval or backend.remaining() <= reserve_seconds:
                raise TimeoutError('Inspect sample missed its scheduled slot or safe submission deadline')
            stage = 'snapshot'
            requested_at = time.monotonic_ns()
            raw, cursor = inspect_extension.snapshot(Backend(session, child_deadline(backend.end)),
                                                     export, request, *expected, admission)
            received_at = time.monotonic_ns()
            stage = 'world_after'
            if world(backend) != expected:
                raise ValueError('Owned world changed during an inspect sample')
            backend.remaining()
            stage = 'producer_clock'
            if samples and cursor['clock'] <= samples[-1]['sample']['clock']:
                raise ValueError('Inspect series requires advancing producer monotonic sample times')
            if check_sample is not None:
                stage = 'effect_witness'
                check_sample(raw, cursor)
            row = {'result': raw, 'sample': cursor, 'requestedAtMonotonicNs': requested_at,
                   'receivedAtMonotonicNs': received_at}
            if until is not None:
                stage = 'comparison'
                row['comparison'] = _compare(raw, samples, until)
                row['acceptedAtMonotonicNs'] = time.monotonic_ns()
            samples.append(row)
            session.state.setdefault('testExtensionReadCursors', {})[provider] = cursor
            # Session.tool has already persisted the raw reply. The echoed nonce
            # ties it to this independently validated, ordered acceptance marker.
            stage = 'evidence'
            session.log('test-extension-series-sample', runId=evidence['runId'], step=step, provider=provider,
                        sampleNumber=sample_number, requestNonce=raw['sample']['requestNonce'], sample=cursor,
                        requestedAtMonotonicNs=requested_at, receivedAtMonotonicNs=received_at,
                        **({key: row[key] for key in ('comparison', 'acceptedAtMonotonicNs')} if until is not None else {}))
            if until is not None and row['comparison']['matchingStreak'] >= until['consecutiveSamples']:
                break
        stage = 'deadline'
        backend.remaining()
    except MemoryError:
        raise
    except (Exception, KeyboardInterrupt) as error:
        from .runner import atomic_json

        path = session.dir / f'test-extension-series-{step["section"]}-{step["index"]:03d}-partial.json'
        failure = {'stage': stage, 'sampleNumber': sample_number, 'exceptionType': type(error).__name__}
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
