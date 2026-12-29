"""Corroborate observed menu transitions using the owned world guard journal."""

from .world_events import EventCursor, EventError, WORLD_CHANGES, lifecycle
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
    stream = EventCursor(cursor)
    page_seen = False
    events = []
    for line, row in rows:
        if not start_line < line <= finish_line:
            continue
        if not json_equal(row.get('game'), game):
            raise ValueError('game-identity-changed')
        if row['kind'] == VALIDATED:
            if (type(row.get('cursor')) is not int or row['cursor'] != stream.position
                    or not page_seen or not stream.caught_up
                    or type(row.get('generation')) is not int or row['generation'] != generation):
                raise ValueError('unreconciled-world-guard')
            page_seen = False
            continue
        if type(row.get('cursorRequested')) is not int or row['cursorRequested'] != stream.position:
            raise ValueError('invalid-event-envelope')
        try:
            events.extend(stream.advance(row.get('envelope')))
        except EventError as error:
            raise ValueError(error.reason) from error
        page_seen = True
    if (type(finish.get('cursor')) is not int or stream.position != finish['cursor']
            or page_seen and not stream.caught_up):
        raise ValueError('unreconciled-event-stream')
    return cursor, stream.position, events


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
        if lifecycle(event) in WORLD_CHANGES or event['topic'] == 'scene.cellLoaded':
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
