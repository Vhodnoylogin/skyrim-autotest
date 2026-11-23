"""Initial executor world epoch, established by native events and settled gameplay."""
import copy
import time

from .owned_saves import Events, lifecycle


def current_transition_key(state):
    for key in ('ownedLoadTransition', 'probeFixtureTransition'):
        if state.get(key):
            return key
    return 'initialWorldTransition'


def completed_transition(state):
    key = current_transition_key(state)
    transition = state.get(key, {})
    generation = state.get('ownedWorldGeneration')
    if (transition.get('completed') is not True or transition.get('worldInvalidated') is True
            or state.get('gameplayBootstrap', {}).get('completed') is not True
            or not state.get('game') or state['game'] != transition.get('afterGame')
            or type(generation) is not int or generation <= 0 or generation != transition.get('worldGeneration')):
        raise ValueError('Current world generation is unavailable or invalidated')
    return key, transition


def guard_checkpoint(backend):
    """Advance the authoritative native event stream and capture its checkpoint."""
    backend.guard_world()
    state = backend.s.state
    key, transition = completed_transition(state)
    return {'transitionKey': key, 'game': copy.deepcopy(state['game']),
            'worldGeneration': transition['worldGeneration'], 'cursor': transition['cursor'],
            'port': state['port']}


class InitialWorld:
    def __init__(self, session, mode, *, probe_fixture=False):
        from .platform import Backend
        self.s, self.mode = session, mode
        self.probe_fixture = probe_fixture
        key = 'probeFixtureTransition' if probe_fixture else 'initialWorldTransition'
        if session.state.get(key):
            raise ValueError('World transition already requested; no replay')
        game = copy.deepcopy(session.state.get('game'))
        if not isinstance(game, dict) or not game.get('pid') or not game.get('birth'):
            raise ValueError('Initial world requires an exact owned game identity')
        origin = None
        if probe_fixture:
            source_key, source = completed_transition(session.state)
            if session.state.get('probeObjectLive'):
                raise ValueError('Grip fixture transfer requires the prior probe reference to be retired')
            Backend(session, time.monotonic() + 3).guard_world()
            cursor = source['cursor']
            origin = {'transitionKey': source_key, 'worldGeneration': source['worldGeneration'], 'cursor': cursor}
        else:
            cursor = session.capture_probe_cursor()
        self.events = Events(Backend(session, time.monotonic()+360), cursor, transition_key=key)
        self.record = dict(completed=False, mode=mode, beforeGame=game,
                           cursorBefore=cursor, cursor=cursor, events=[])
        if origin is not None:
            self.record['fromWorld'] = origin
        session.state[key] = self.record
        session.save()

    def read(self):
        if self.s.state.get('game') != self.record['beforeGame']:
            raise ValueError('Initial world process identity changed')
        self.events.cursor = self.record['cursor']
        fresh = self.events.read()
        self.record['events'].extend(copy.deepcopy(fresh))
        self.record['cursor'] = self.events.cursor
        names = [lifecycle(e) for e in self.record['events']
                 if lifecycle(e) in ('preLoadGame', 'postLoadGame', 'newGame')]
        if self.mode == 'fixture':
            if names not in ([], ['preLoadGame'], ['preLoadGame', 'postLoadGame']):
                raise ValueError('Initial fixture lacks a unique ordered native load transition')
        elif self.probe_fixture and names:
            raise ValueError('Unexpected lifecycle change during probe cell transfer')
        elif any(n != 'newGame' for n in names) or len(names) > 1:
            raise ValueError('Unexpected save load or repeated New Game during initial world')
        self.s.save()
        return names

    def fixture_loaded(self):
        return self.read() == ['preLoadGame', 'postLoadGame']

    def complete(self, scene, menus, *, expected_cell=None):
        if self.record['completed']:
            raise ValueError('Initial world transition already completed; no replay')
        names = self.read()
        state = self.s.state
        if self.mode == 'fixture' and names != ['preLoadGame', 'postLoadGame']:
            raise ValueError('Initial fixture has no native pre/post load completion')
        from .readiness_state import gameplay_ready
        if not gameplay_ready(scene, menus, expected_cell or state.get('scenario', {}).get('cell')):
            raise ValueError('Initial world is not actual gameplay')
        if self.mode == 'new-game':
            if state.get('configuration', {}).get('game_edition') == 'se' and names != ['newGame']:
                raise ValueError('SE New Game requires the actual unique native newGame lifecycle, not only a menu/cell transition')
            from .bootstrap import new_game_transition
            proof = state.get('newGameStarted', {})
            if (proof.get('saveLoaded') is not False or proof.get('consoleBootstrap') is not False
                    or not proof.get('events') or not all(e in self.record['events'] for e in proof['events'])):
                raise ValueError('Initial New Game transition proof is unavailable')
            fresh = proof['events']
            closed = [e for e in fresh if e.get('topic') == 'menu' and
                      e.get('data') == dict(name='Main Menu', opening=False)]
            loading = [e for e in fresh if e.get('topic') == 'menu' and
                       e.get('data') == dict(name='Loading Menu', opening=True)]
            loaded = [e for e in fresh if e.get('topic') == 'scene.cellLoaded']
            if not new_game_transition(closed, loading, loaded, proof.get('initialScene', {})):
                raise ValueError('Initial New Game lacks native menu/loading/cell provenance')
        if self.mode == 'cell' and not any(
                e.get('topic') == 'scene.cellLoaded' and isinstance(e.get('data'), dict)
                and e['data'].get('cell') == scene.get('cell', {}).get('editorId')
                for e in self.record['events']):
            raise ValueError('Initial cell has no fresh native cell-loaded event')
        generation = state.get('ownedWorldGeneration', 0)
        if type(generation) is not int or generation < 0:
            raise ValueError('Initial world epoch is malformed')
        state['ownedWorldGeneration'] = generation+1
        self.record.update(completed=True, afterGame=copy.deepcopy(state['game']),
                           worldGeneration=generation+1, scene=copy.deepcopy(scene),
                           menus=copy.deepcopy(menus),
                           basis='contiguous native initial transition and common settled gameplay; executor epoch, not atomic engine generation')
        self.s.save()
        event = 'probe-fixture-world-completed' if self.probe_fixture else 'initial-world-completed'
        self.s.log(event, transition=copy.deepcopy(self.record))
