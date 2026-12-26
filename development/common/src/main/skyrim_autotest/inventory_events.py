"""Corroborate observed menu transitions using the owned world guard journal."""

from .owned_saves import lifecycle
from .semantic_companion import json_equal


ENVELOPE = 'owned-save-lifecycle-envelope'
VALIDATED = 'platform-current-world-validated'
_TRANSITION_DIRECTIONS = {'inventory-open': True, 'inventory-close': False}


def _window(rows, begin, end):
    """Reconcile all original envelopes from the first guard through the last."""
    start_line, anchor = begin
    finish_line, finish = end
    cursor, game, generation = anchor.get('cursor'), anchor.get('game'), anchor.get('generation')
    if (type(cursor) is not int or cursor < 0 or type(game) is not dict or not game
            or type(generation) is not int or generation <= 0):
        raise ValueError('unbound-world')
    starting_cursor = cursor
    head = None
    events = []
    for line, row in rows:
        if not start_line < line <= finish_line:
            continue
        if not json_equal(row.get('game'), game):
            raise ValueError('game-identity-changed')
        if row['kind'] == VALIDATED:
            if (type(row.get('cursor')) is not int or row['cursor'] != cursor or head != cursor
                    or type(row.get('generation')) is not int or row['generation'] != generation):
                raise ValueError('unreconciled-world-guard')
            head = None
            continue
        envelope = row.get('envelope')
        if (type(row.get('cursorRequested')) is not int or row['cursorRequested'] != cursor
                or type(envelope) is not dict or type(envelope.get('events')) is not list
                or type(envelope.get('headSeq')) is not int):
            raise ValueError('invalid-event-envelope')
        producer_head = envelope['headSeq']
        if producer_head < max(cursor, head if head is not None else cursor):
            raise ValueError('event-stream-reset')
        for event in envelope['events']:
            if (type(event) is not dict or type(event.get('seq')) is not int or event['seq'] != cursor + 1
                    or event['seq'] > producer_head or type(event.get('topic')) is not str):
                raise ValueError('event-stream-gap')
            cursor = event['seq']
            events.append(event)
        head = producer_head
    if cursor != finish['cursor']:
        raise ValueError('unreconciled-event-stream')
    return starting_cursor, cursor, events


def observe(rows, samples, returned_line, action, *, expected_world=None):
    """Summarize only events recorded across the Inventory sample bracket."""
    source = 'devbench-game-events'

    def unavailable(reason, **context):
        return {'source': source, 'status': 'unavailable', 'reason': reason,
                'continuousPauseProven': False, **context}

    guarded = [(line, row) for line, row in rows if row['kind'] == VALIDATED]
    begin = next((entry for entry in reversed(guarded) if entry[0] < samples['firstLine']), None)
    end = next((entry for entry in guarded if samples['lastLine'] < entry[0] < returned_line), None)
    if begin is None or end is None:
        return unavailable('missing-bracketing-world-guards')
    if expected_world is not None:
        game, generation = expected_world
        if not (json_equal(begin[1].get('game'), game) and json_equal(begin[1].get('generation'), generation)):
            return unavailable('unexpected-world')
    try:
        start, finish, events = _window(rows, begin, end)
    except ValueError as error:
        return unavailable(str(error))

    context = {'beforeGuardLine': begin[0], 'afterGuardLine': end[0],
               'cursorBefore': start, 'cursorAfter': finish}
    changes = []
    for event in events:
        if lifecycle(event) in ('newGame', 'preLoadGame', 'postLoadGame') or event['topic'] == 'scene.cellLoaded':
            raise ValueError('Observed a world transition inside the Inventory sample bracket')
        if event['topic'] != 'menu':
            continue
        data = event.get('data')
        if type(data) is not dict or type(data.get('name')) is not str or type(data.get('opening')) is not bool:
            return unavailable('malformed-menu-event', **context)
        if data['name'] == 'InventoryMenu':
            changes.append({'sequence': event['seq'], 'opening': data['opening']})
    expected = _TRANSITION_DIRECTIONS.get(action)
    if expected is not None and not changes:
        return unavailable('expected-menu-event-unobserved', **context)
    if changes and (expected is None or len(changes) != 1 or changes[0]['opening'] is not expected):
        raise ValueError('Observed Inventory menu events contradict the declared action')
    return {'source': source, 'status': 'observed-stream', **context, 'menuTransitions': changes,
            'continuousPauseProven': False}
