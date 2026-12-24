"""Durable receipts and journal scope for one declared scenario step."""

from contextvars import ContextVar
import time
import uuid

from .restart_budget import digest


_active = ContextVar('scenario_step_evidence', default=None)


class ObservationUnavailable(ValueError):
    """A required observation cannot be attributed to the declared scope."""

    def __init__(self, path, reason):
        super().__init__(f'{reason}: {path}')
        self.path = path


def journal_context(session):
    receipt = _active.get()
    if receipt is not None and receipt.session is session:
        return {'receiptId': receipt.receipt_id, 'section': receipt.identity['section'],
                'index': receipt.identity['index'], 'requestAttempt': receipt.attempt}
    return None


class StepReceipt:
    """Keep a started receipt through hard termination and bind accepted replies."""

    def __init__(self, session, identity, step):
        self.session = session
        self.identity = identity
        self.receipt_id = uuid.uuid4().hex
        self.name = f"scenario-step-{identity['section']}-{identity['index']:03d}-{self.receipt_id}"
        self.attempt = 0
        self.last_reply = None
        self.failure = None
        self.completed = False
        self.poll_summary = None
        if step.get('poll') and step['tool'] != 'test-extension':
            self.poll_summary = {'successfulObservations': 0,
                                 'firstObservationElapsedNs': None, 'lastObservationElapsedNs': None}
        self.record = {'schemaVersion': 1, 'contract': 'scenario-step-receipt/1',
                       'receiptId': self.receipt_id, 'runId': session.state.get('id'),
                       'step': identity, 'stepSha256': digest(step), 'tool': step['tool'],
                       'status': 'started', 'startedMonotonicNs': time.monotonic_ns()}

    def _save(self):
        from .runner import atomic_json
        if self.poll_summary is not None and self.record['status'] != 'started':
            self.record['pollSummary'] = dict(self.poll_summary)
        atomic_json(self.session.dir / (self.name + '.receipt.json'), self.record)

    def __enter__(self):
        self._save()
        self.token = _active.set(self)
        return self

    def received(self, reply):
        self.last_reply = {'requestAttempt': self.attempt, 'receivedMonotonicNs': time.monotonic_ns(),
                           'result': reply}

    def observe_poll(self):
        if self.poll_summary is not None:
            elapsed = self.last_reply['receivedMonotonicNs'] - self.record['startedMonotonicNs']
            if self.poll_summary['successfulObservations'] == 0:
                self.poll_summary['firstObservationElapsedNs'] = elapsed
            self.poll_summary['lastObservationElapsedNs'] = elapsed
            self.poll_summary['successfulObservations'] += 1

    def complete(self, reply, asserted):
        from .runner import atomic_json, sha
        artifact = self.session.dir / f"step-{self.identity['index']:03d}.json"
        if artifact.exists():
            # Keep the original legacy response if the same slot is entered again.
            artifact = self.session.dir / (self.name + '.response.json')
        atomic_json(artifact, reply)
        self.record.update(status='passed' if asserted else 'observed',
                           requestAttempts=self.attempt, finishedMonotonicNs=time.monotonic_ns(),
                           response={'file': artifact.name, 'sha256': sha(artifact)})
        self._save()
        self.completed = True

    def __exit__(self, exc_type, error, traceback):
        try:
            if not self.completed and error is not None:
                status = 'failed' if isinstance(error, Exception) else 'interrupted'
                info = dict(self.failure or {})
                info.update(exceptionType=exc_type.__name__, reason=str(error))
                self.record.update(status=status, requestAttempts=self.attempt,
                                   finishedMonotonicNs=time.monotonic_ns(), failure=info)
                if self.last_reply is not None:
                    self.record['lastReply'] = self.last_reply
                self._save()
        except Exception as receipt_error:
            if error is None:
                raise
            error.add_note('Scenario step receipt could not be finalized: ' + str(receipt_error))
        finally:
            _active.reset(self.token)
