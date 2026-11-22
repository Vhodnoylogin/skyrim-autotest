"""Schedule independent owned inspect snapshots without interpreting provider data."""
import time

from . import inspect_extension
from .interactive_bindings import child_deadline
from .platform import Backend


def reserve(export):
    # The ordinary snapshot reserves 50ms beyond the provider-declared minimum.
    return export['inputSchema']['properties']['timeoutMs']['minimum'] / 1000 + .05


def validate(sampling, timeout, reserve_seconds=0):
    if type(sampling) is not dict or set(sampling) != {'samples', 'intervalSeconds'}:
        raise ValueError('Extension sampling requires samples and intervalSeconds')
    count, interval = sampling['samples'], sampling['intervalSeconds']
    if type(count) is not int or not 2 <= count <= 64 or type(interval) not in (int, float) or not .2 <= interval <= 5:
        raise ValueError('Extension sampling requires 2..64 samples and a .2..5 second interval')
    if type(timeout) not in (int, float) or not (count - 1) * interval + reserve_seconds < timeout <= 180:
        raise ValueError('Extension sampling requires an explicit timeout covering the schedule and provider minimum')


def _result(samples, complete):
    clocks = [row['sample']['clock'] for row in samples]
    return {'samples': samples, 'count': len(samples), 'complete': complete,
            'producerSpanNs': clocks[-1] - clocks[0] if len(clocks) >= 2 else None,
            'maximumProducerGapNs': max((end - start for start, end in zip(clocks, clocks[1:])), default=None)}


def collect(backend, export, request, admission, sampling, evidence, attempt, world):
    session = backend.s
    expected = evidence['game'], evidence['worldGeneration']
    interval, count = sampling['intervalSeconds'], sampling['samples']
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
            samples.append({'result': raw, 'sample': cursor, 'requestedAtMonotonicNs': requested_at,
                            'receivedAtMonotonicNs': received_at})
            session.state.setdefault('testExtensionReadCursors', {})[provider] = cursor
            # Session.tool has already persisted the raw reply. The echoed nonce
            # ties it to this independently validated, ordered acceptance marker.
            stage = 'evidence'
            session.log('test-extension-series-sample', runId=evidence['runId'], step=step, provider=provider,
                        sampleNumber=sample_number, requestNonce=raw['sample']['requestNonce'], sample=cursor,
                        requestedAtMonotonicNs=requested_at, receivedAtMonotonicNs=received_at)
        stage = 'deadline'
        backend.remaining()
    except MemoryError:
        raise
    except (Exception, KeyboardInterrupt) as error:
        from .runner import atomic_json

        path = session.dir / f'test-extension-series-{step["section"]}-{step["index"]:03d}-partial.json'
        failure = {'stage': stage, 'sampleNumber': sample_number, 'exceptionType': type(error).__name__}
        try:
            partial = _result(samples, False)
            atomic_json(path, {'schemaVersion': 1, 'evidence': evidence, 'sampling': sampling,
                               'result': partial, 'failure': failure})
            attempt.update(status='failed', seriesArtifact=path.name)
            session.save()
            session.log('test-extension-series-failed', step=step, artifact=path.name, **failure,
                        count=partial['count'], maximumProducerGapNs=partial['maximumProducerGapNs'])
        except Exception as evidence_error:
            error.add_note('Could not preserve partial inspect-series evidence: ' + type(evidence_error).__name__)
        raise
    return _result(samples, True)
