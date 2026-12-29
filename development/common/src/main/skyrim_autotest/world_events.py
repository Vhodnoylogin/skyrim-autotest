"""DevBench world boundaries for live sessions and saved evidence."""

import copy

from .session_guard import devbench_endpoint


LOAD_EVENTS = ('preLoadGame', 'postLoadGame')
WORLD_CHANGES = (*LOAD_EVENTS, 'newGame')


def lifecycle(event):
    """Other topics, including plugin notifications, cannot establish a native transition."""
    if event.get('topic') != 'lifecycle':
        return None
    data = event.get('data')
    if isinstance(data, dict):
        return data.get('event', data.get('type'))


def world_changes(events):
    """Select native boundaries in order without dropping malformed lifecycle records."""
    for event in events:
        if event.get('topic') == 'lifecycle':
            name = lifecycle(event)
            if type(name) is not str or not name:
                raise ValueError('Malformed native world lifecycle event')
            if name in WORLD_CHANGES:
                yield event


def load_complete(changes):
    """Accept only an ordered native pair with a positive SKSE result (DevBench 1.44+).

    A partial pair can occur across polls. A failed attempt is terminal, even
    if the old scene still looks playable or a second attempt later succeeds.
    """
    if len(changes) > len(LOAD_EVENTS):
        raise ValueError('Repeated load transition or New Game during load')
    for event, expected in zip(changes, LOAD_EVENTS):
        if lifecycle(event) != expected or event['data'].get('event') != expected:
            raise ValueError('Load completion lacks unique ordered native preLoadGame and postLoadGame')
    if len(changes) < len(LOAD_EVENTS):
        return False
    result = changes[-1]['data']
    if result.get('loaded') is not True or result.get('success', True) is not True:
        raise ValueError('Native lifecycle reported a failed owned load or missing postLoadGame.loaded=true')
    return True


class EventError(ValueError):
    """Stable archive reason plus a diagnostic for the live caller."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


class EventCursor:
    """Validate one contiguous stream. A short page still commits its advertised head."""

    def __init__(self, position):
        if type(position) is not int or position < 0:
            raise ValueError('Native lifecycle cursor is unavailable or malformed')
        self.position = position
        self.head = None

    @property
    def caught_up(self):
        return self.position == self.head

    def advance(self, envelope, *, require_data=False):
        if (type(envelope) is not dict or type(envelope.get('events')) is not list
                or type(envelope.get('headSeq')) is not int):
            raise EventError('invalid-event-envelope', 'Malformed native lifecycle event stream')
        head, events = envelope['headSeq'], envelope['events']
        if head < (self.position if self.head is None else self.head):
            raise EventError('event-stream-reset', 'Native lifecycle stream reset')
        # Commit the page only after checking every row, including the tail.
        position = self.position
        for event in events:
            position += 1
            if type(event) is not dict or type(event.get('seq')) is not int or event['seq'] != position:
                raise EventError('event-stream-gap', 'Native lifecycle event gap')
            if position > head:
                raise EventError('event-stream-gap', 'Lifecycle event exceeds producer head')
            if type(event.get('topic')) is not str or not event['topic']:
                raise EventError('event-stream-gap', 'Native lifecycle event topic is unavailable or malformed')
            if require_data and type(event.get('data')) is not dict:
                raise EventError('event-stream-gap', 'Malformed native lifecycle event data')
        self.position, self.head = position, head
        return events


class MainMenuEvents:
    """Use the same event rules at startup, on exit and when reviewing the exit journal."""

    def __init__(self, position):
        self.stream = EventCursor(position)
        self.loaded = False
        self.opened = False

    def observe(self, envelope):
        events = self.stream.advance(envelope, require_data=True)
        for event in events:
            data = event['data']
            if event['topic'] == 'lifecycle':
                name = lifecycle(event)
                if type(name) is not str or not name or name in WORLD_CHANGES:
                    raise ValueError('Unexpected world transition or invalid lifecycle at Main Menu')
                if name == 'dataLoaded':
                    self.loaded = True
            elif event['topic'] == 'menu' and data.get('name') == 'Main Menu':
                if type(data.get('opening')) is not bool:
                    raise ValueError('Malformed Main Menu transition')
                self.opened = data['opening']
        return events


class Events:
    """Read contiguous batches from the owned endpoint without advancing over a gap."""

    def __init__(self, backend, cursor, *, transition_key=None, probe_binding=None, save_action=None):
        self.backend, self.cursor = backend, cursor
        self.transition_key = transition_key
        self.probe_binding = probe_binding
        self.save_action = save_action

    def read(self):
        from .transport import request
        b, collected = self.backend, []
        stream = EventCursor(self.cursor)
        provenance = {'transitionKey': self.transition_key} if self.transition_key else {}
        if self.probe_binding is not None:
            provenance['probeBinding'] = self.probe_binding
        if self.save_action is not None:
            provenance['saveAction'] = self.save_action
        for _ in range(3):
            port, fenced = devbench_endpoint(b.s)
            game = copy.deepcopy(b.s.state.get('game'))
            envelope = request(port, 'api/events?since=' + str(self.cursor), timeout=min(3, b.remaining()))
            b.s.log('owned-save-lifecycle-envelope', runId=b.s.state.get('id'),
                    game=game, port=port, cursorRequested=self.cursor,
                    loadOrdinal=b.s.state.get('ownedLoadTransition', {}).get('ordinal'),
                    restartOrdinal=b.s.state.get('gameRestartTransition', {}).get('ordinal'),
                    envelope=envelope, **provenance)
            if fenced:
                devbench_endpoint(b.s)
            collected.extend(stream.advance(envelope))
            self.cursor = stream.position
            if stream.caught_up:
                return collected
        raise ValueError('Unseen lifecycle head could not be reconciled within the bound')
