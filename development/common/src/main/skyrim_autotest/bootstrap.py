"""Owned startup and world loading, completed before subject scenario dispatch."""
import json
from pathlib import Path
import time

from .session_guard import fence_devbench
from . import startup_world
from .component_selection import HAS_VR
if HAS_VR:
    from . import vr_probe
from .editions import INITIAL_WORLD_REQUIREMENT


def advance_calibration(session):
    """Bounded physical candidates only while the exact calibration stays open."""
    menus = session.tool('menu', {'action': 'list'})
    if 'CalibrationOptionMenu' not in menus.get('openMenus', []):
        return False
    if menus.get('messageBoxOpen'):
        startup_world.guard_fixture_modal(session)
        menus = session.tool('menu', {'action': 'list'})
    scene = session.tool('inspect', {'kind': 'scene'})
    if menus.get('messageBoxOpen') or scene.get('cell', {}).get('editorId') != 'VRPlayroom01':
        raise AssertionError('Calibration screen identity is ambiguous; no startup input sent')
    if session.state.get('inputBackend') != 'driver' or session.state.get('driverBackend') != 'file':
        raise AssertionError('Known calibration screen requires qualified physical input backend')
    session.phase('gameplay-startup-calibration-button', 25)
    end = min(time.monotonic()+20, getattr(session, 'deadline', float('inf')))
    from .readiness_reads import ReadinessSession
    # Expiry must prevent another press, never the local neutral release.
    release_session = session.session if isinstance(session, ReadinessSession) else session
    session = ReadinessSession(session, end)

    def current_screen():
        current = session.tool('menu', {'action': 'list'})
        if current.get('messageBoxOpen'):
            startup_world.guard_fixture_modal(session)
            current = session.tool('menu', {'action': 'list'})
        if 'CalibrationOptionMenu' not in current.get('openMenus', []):
            session.log('gameplay-startup-screen-cleared', menus=current)
        return current

    candidates = (('right','trigger'), ('left','trigger'),
                  ('right','grip'), ('left','grip'))
    for attempt, (hand, button) in enumerate(candidates, 1):
        # Every candidate needs a new known-screen observation and owned scene
        # read; a different world or unknown dialog never receives input.
        while True:
            current = current_screen()
            while 'Fader Menu' in current.get('openMenus', []):
                if time.monotonic() >= end:
                    raise AssertionError('Startup fade remained active; no further calibration input sent')
                time.sleep(.25)
                current = current_screen()
            if 'CalibrationOptionMenu' not in current.get('openMenus', []):
                return True
            scene = session.tool('inspect', {'kind':'scene'})
            current = current_screen()
            if 'CalibrationOptionMenu' not in current.get('openMenus', []):
                return True
            if 'Fader Menu' not in current.get('openMenus', []):
                break
        unexpected = set(current.get('openMenus', []))-{'CalibrationOptionMenu','HUD Menu'}
        if (current.get('messageBoxOpen') or unexpected or
                scene.get('cell',{}).get('editorId') != 'VRPlayroom01'):
            raise AssertionError('Calibration screen identity changed; no further startup input sent')
        if time.monotonic() >= end:
            raise TimeoutError('Startup calibration input deadline exhausted')
        session.log('gameplay-startup-screen', menus=current, scene=scene,
                    attempt=attempt, hand=hand, button=button)
        from . import hardware
        frame = hardware.neutral()
        mask = 1 << (33 if button == 'trigger' else 2)
        frame[hand]['controller'].update(pressed=mask, touched=0,
            axes=[[0,0], [1 if button == 'trigger' else 0,0], [0,0], [0,0], [0,0]])
        try:
            publication = session.tool('driver', {'action':'publish','holdSeconds':2,'frame':frame})
            time.sleep(min(.35, max(0,end-time.monotonic())))
            acknowledgement = session.tool('driver', {'action':'status'})
            session.log('gameplay-startup-input-observed', attempt=attempt, hand=hand, button=button,
                        publication=publication, driverStatus=acknowledgement,
                        basis='Driver acknowledgement is separate from actual menu closure')
        finally:
            release_session.tool('driver', {'action':'release'})
        observe_end = min(end,time.monotonic()+2)
        while time.monotonic() < observe_end:
            current = current_screen()
            if 'CalibrationOptionMenu' not in current.get('openMenus', []):
                return True
            time.sleep(min(.25,max(0,observe_end-time.monotonic())))
    raise AssertionError('Startup calibration remained open after bounded observed trigger/grip candidates')


def start_new_game(session, cell):
    """Select the actual NEW item through the identified stock SE/VR movie."""
    if session.state.get('configuration', {}).get('se_new_game_ui') is True:
        from .startup_ui import start_new_game as direct_start
        return direct_start(session, cell)
    from . import startup_ui
    from .api_contract import supports
    from .transport import request
    menu, root = 'Main Menu', startup_ui.MOVIE
    batch = supports(session.state, 'gfxBatch')
    ui = startup_ui.papyrus_ui(session, menu, 'SetInt', 'InvokeInt', 'InvokeBool', reads=not batch)

    def main_state():
        menus = session.tool('menu', {'action': 'list'})
        if menus.get('messageBoxOpen'):
            startup_world.guard_fixture_modal(session)
            menus = session.tool('menu', {'action': 'list'})
        if menu not in menus.get('openMenus', []):
            return None
        if batch:
            return startup_ui.snapshot(session)
        return {'state': ui('GetString', root + '.strCurrentState')}

    def wait_for(state, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            view = main_state()
            if view and view['state'] == state:
                return view
            time.sleep(.25)
        raise AssertionError('New Game did not expose ' + state)

    def selected_new(view, state):
        if not view or view['state'] != state:
            return False
        if batch:
            return startup_ui.selection(view, state, selected=True)
        return (ui('GetInt', root + '.MainList.selectedEntry.index') == 1
                and ui('GetString', root + '.MainList.selectedEntry.text') == '$NEW')

    session.phase('gameplay-new-game-menu', 45)
    session.log('new-game-loaded-plugins', result=session.tool('inspect', {'kind': 'mods'}))
    view = wait_for('Main', 20)
    if not batch:
        count = ui('GetInt', root + '.MainList.entryList.length')
        if type(count) is not int or not 1 <= count <= 12:
            raise AssertionError('New Game menu list metadata unavailable')
        view['entries'] = []
        for index in range(count):
            path = f'{root}.MainList.entryList.{index}'
            view['entries'].append({'position': index, 'text': ui('GetString', path + '.text'),
                                    'index': ui('GetInt', path + '.index'), 'disabled': ui('GetBool', path + '.disabled')})
    session.log('new-game-menu-items', entries=view['entries'])
    entry = startup_ui.selection(view, 'Main')
    ui('SetInt', root + '.MainList.selectedIndex', entry['position'])
    if not selected_new(main_state(), 'Main'):
        raise AssertionError('New Game selection changed before activation')
    ui('InvokeInt', root + '.MainList.onItemPress', 0)
    if not selected_new(wait_for('MainConfirm', 10), 'MainConfirm'):
        raise AssertionError('Main menu confirmation is for a different action')
    before = session.tool('inspect', {'kind': 'state'})
    if before.get('vr') is True:
        before = dict(before, playroom=session.tool('inspect', {'kind': 'scene'}).get('cell'))
    baseline = request(session.state['port'], 'api/events')
    last_seq = max([event.get('seq', 0) for event in baseline.get('events', [])] + [0])
    session.log('new-game-request', selection=entry, before=before, afterSeq=last_seq)
    session.phase('gameplay-new-game-load', 120)
    ui('InvokeBool', root + '.onAcceptPress', False)
    return wait_new_game_transition(session, cell, entry, before, last_seq)


def wait_new_game_transition(session, cell, selection, before, last_seq):
    from .transport import request
    end = time.monotonic() + 90
    last_logged_seq = last_seq
    while time.monotonic() < end:
        events = request(session.state['port'], 'api/events')
        fresh = [event for event in events.get('events', [])
                  if event.get('seq', 0) > last_seq
                  and event.get('frame', 0) >= before['frame']]
        if fresh and fresh[-1].get('seq', 0) != last_logged_seq:
            last_logged_seq = fresh[-1]['seq']
            session.log('new-game-transition-events', events=fresh)
        if any(event.get('topic') == 'lifecycle' and
               event.get('data', {}).get('event') in ('preLoadGame', 'postLoadGame')
               for event in fresh):
            raise AssertionError('New Game unexpectedly used a save-load transition')
        closed = [event for event in fresh if event.get('topic') == 'menu'
                  and event.get('data') == {'name': 'Main Menu', 'opening': False}]
        loading = [event for event in fresh if event.get('topic') == 'menu'
                   and event.get('data') == {'name': 'Loading Menu', 'opening': True}]
        loaded = [event for event in fresh if event.get('topic') == 'scene.cellLoaded'
                  and isinstance(event.get('data', {}).get('cell'), str)
                  and event['data']['cell'] not in ('', 'VRPlayroom01')]
        fallback = not loaded and before.get('vr') is True and any(
            e.get('topic') == 'menu' and e.get('data') == {'name': 'RaceSex Menu', 'opening': True} for e in fresh)
        initial_scene = session.tool('inspect', {'kind': 'scene'}) if closed and loading and (loaded or fallback) else {}
        if initial_scene:
            initial_menus = session.tool('menu', {'action': 'list'})
            proof = dict(events=fresh, selection=selection, initialScene=initial_scene, initialMenus=initial_menus,
                         requestedFixtureCell=cell, saveLoaded=False, consoleBootstrap=False,
                         lifecycleNewGameObserved=any(e.get('topic') == 'lifecycle' and
                                                      e.get('data', {}).get('event') == 'newGame' for e in fresh))
            if fallback:
                proof['vrCreation'] = dict(before=before, cursor=last_seq,
                                           after=session.tool('inspect', {'kind': 'state'}),
                                           scene=session.tool('inspect', {'kind': 'scene'}))
            if not verified_start(session.state, proof):
                time.sleep(.5)
                continue
            if {'Main Menu','Loading Menu'} & set(initial_menus.get('openMenus',[])):
                time.sleep(.5)
                continue
            proof['evidenceBasis'] = ('Identified NEW, VR playroom exit, loading cycle and fresh character creation'
                                      if fallback else 'Identified NEW confirmation and fresh menu/loading/cell transition')
            session.state['newGameStarted'] = proof
            check = {'name': 'new game world transition observed', 'result': 'passed',
                     'observation': session.state['newGameStarted'],
                     'provenance': {'schemaVersion': 1, 'component': 'skyrim-autotest',
                                    'stage': 'bootstrap', 'role': 'tooling',
                                    'runId': session.state['id'],
                                    'checkId': 'new-game-world-transition'}}
            session.state.setdefault('checks', []).append(check)
            session.save()
            # A report consumer must corroborate this same-run identity in both
            # retained state and the durable event log, never trust its name alone.
            session.log('executor-check', name=check['name'], result=check['result'],
                        provenance=check['provenance'])
            session.log('gameplay-new-game-started', events=fresh if fallback else loaded, basis=proof['evidenceBasis'])
            return
        time.sleep(.5)
    session.log('new-game-transition-timeout', events=events,
                menus=session.tool('menu', {'action': 'list'}),
                scene=session.tool('inspect', {'kind': 'scene'}))
    raise AssertionError('New Game request had no verified fresh world transition')


def new_game_transition(closed, loading, loaded, scene):
    """Alternate starts choose the initial cell; the fixture cell comes afterward."""
    from .readiness_state import world_loaded
    if not closed or not loading or not world_loaded(scene):
        return False
    current = scene['cell']['editorId']
    return any(closed[0]['seq'] <= loading[0]['seq'] < event['seq']
               and event.get('data', {}).get('cell') == current for event in loaded)


def verified_start(state, proof):
    """Re-evaluate live and archived evidence. This admits startup UI, never gameplay."""
    from .readiness_state import menus_block_gameplay, world_loaded
    from .exit_projection import process_identity

    fresh, scene = proof['events'], proof.get('initialScene', {})
    menus = [e for e in fresh if e.get('topic') == 'menu']
    closed = [e for e in menus if e.get('data') == dict(name='Main Menu', opening=False)]
    loading = [e for e in menus if e.get('data') == dict(name='Loading Menu', opening=True)]
    loaded = [e for e in fresh if e.get('topic') == 'scene.cellLoaded']
    if 'vrCreation' not in proof:
        return new_game_transition(closed, loading, loaded, scene)
    # Official VR may omit cellLoaded entirely. Never override a conflicting cell,
    # a stale menu, a different game, a missing event or a save transition.
    record, game = state.get('initialWorldTransition', {}), state.get('game')
    sample = proof['vrCreation']
    before, after, cursor = sample['before'], sample['after'], sample['cursor']
    target, again = scene.get('cell'), sample['scene']
    entry = proof.get('selection', {})
    opening = 'RaceSex Menu'
    if (state.get('configuration', {}).get('game_edition', 'vr') != 'vr'
            or not process_identity(game) or game != record.get('beforeGame') or record.get('mode') != 'new-game'
            or type(cursor) is not int or not 0 <= record.get('cursorBefore', -1) <= cursor
            or not fresh or entry.get('text') != '$NEW' or entry.get('index') != 1 or entry.get('disabled') is not False
            or not all(s.get('vr') is True and s.get('exe') == 'SkyrimVR.exe' and s.get('pid') == game['pid']
                       and s.get('port') == state.get('port') and type(s.get('frame')) is int for s in (before, after))
            or (before.get('playroom') or {}).get('editorId') != 'VRPlayroom01'
            or not world_loaded(scene) or not world_loaded(again) or again['cell'] != target
            or not target.get('formId') or target['formId'] == before['playroom'].get('formId')
            or menus_block_gameplay(proof['initialMenus'], allowed=opening, required=True)
            or any(e.get('data', {}).get('cell') != 'VRPlayroom01' for e in loaded)):
        return False
    frame = before['frame']
    for seq, event in enumerate(fresh, cursor + 1):
        if (type(event.get('seq')) is not int or event['seq'] != seq or type(event.get('frame')) is not int
                or not frame <= event['frame'] <= after['frame']
                or event.get('topic') == 'lifecycle' and event.get('data', {}).get('event') != 'newGame'):
            return False
        frame = event['frame']
    expected = [dict(name='Main Menu', opening=False), dict(name='Loading Menu', opening=True),
                dict(name='Loading Menu', opening=False), dict(name=opening, opening=True)]
    return [e['data'] for e in menus if e['data'].get('name') in ('Main Menu', 'Loading Menu', opening)] == expected


def _character_confirmation(settings, modal):
    """Match the entire stock prompt in a single transport encoding."""
    index, buttons = modal.get('cancelIndex'), modal.get('buttons')
    if type(index) is not int or not isinstance(buttons, list) or len(buttons) != 2:
        return False
    labels = {1: ('sYes', 'sNo'), -1: ('sOK', 'sCancel')}.get(index)
    if labels is None:
        return False
    shown = (modal.get('bodyText'), *buttons)
    for prompt in ('sRSMConfirm', 'sRSMFinishedWarning'):
        expected = tuple(settings.get(key) for key in (prompt, *labels))
        if expected[1] != expected[2] and startup_world.matches_ui(shown, expected):
            return True
    return False


def complete_character_creation(session):
    """Finish the identified character menu, preserving its current appearance."""
    from .api_contract import validate_description
    from .startup_ui import papyrus_ui
    menu = 'RaceSex Menu'
    ui = papyrus_ui(session, menu, 'SetString', 'SetBool', 'InvokeBool', 'InvokeInt')
    validate_description('Game', session.tool('papyrus', {'action': 'describe', 'script': 'Game'}),
                         'globalFunctions', {'GetGameSettingString': ['string']})
    root = '_root.RaceSexMenuBaseInstance.RaceSexPanelsInstance'
    identity = {'core': ui('GetString', root + '.bottomBar._name'),
                'stock': ui('GetString', root + '.NameEntryInstance._name')}
    session.log('startup-waiting-for-input', menu=menu, identity=identity,
                reason='Character creation must finish before scenario input')
    core = identity['core'] == 'bottomBar'
    stock = identity['stock'] == 'NameEntryInstance'
    if core == stock:
        raise AssertionError('Unidentified or ambiguous character creation UI')
    entry = root + ('.textEntry' if core else '.NameEntryInstance')
    field_identity = {'entry': ui('GetString', entry + '._name'),
                      'input': ui('GetString', entry + '.TextInputInstance._name')}
    session.log('character-name-field-identity', result=field_identity)
    if field_identity != {'entry': 'textEntry' if core else 'NameEntryInstance',
                          'input': 'TextInputInstance'}:
        raise AssertionError('Character name field identity unavailable; no completion input sent')
    settings = {}
    for key in ('sRSMConfirm', 'sRSMFinishedWarning', 'sYes', 'sNo', 'sOK', 'sCancel'):
        settings[key] = session.tool('papyrus', {'action': 'call', 'script': 'Game',
                                   'function': 'GetGameSettingString', 'args': [key]})['returned']
    session.log('character-creation-settings', values=settings)
    # These calls execute inside the owned game's UI/Papyrus transport; no
    # desktop keyboard or mouse is sent. Foreground policy must not prevent
    # an otherwise verified native character-creation transition.
    session.log('character-creation-native-routing', transport='papyrus-ui-and-native-menu',
                foregroundRequired=False, acceptedAsReadinessProof=False)
    if menu not in session.tool('menu', {'action': 'list'}).get('openMenus', []):
        raise AssertionError('Character menu changed before completion request')
    ui('InvokeInt', root + '.onDoneClicked', 0)
    deadline = time.monotonic() + 15
    text_entry_requested = False
    while time.monotonic() < deadline:
        menus = session.tool('menu', {'action': 'list'})
        if menus.get('messageBoxOpen'):
            modal = session.tool('menu', {'action': 'describe'})
            session.log('character-creation-confirmation', result=modal)
            if (menus['messageBoxOpen'] is not True or menu not in menus.get('openMenus', [])
                    or not _character_confirmation(settings, modal)):
                raise AssertionError('Unclassified character confirmation; no answer sent')
            fresh = session.tool('menu', {'action': 'describe'})
            if fresh != modal:
                raise AssertionError('Character confirmation changed before answer')
            session.tool('menu', {'action': 'accept', 'index': 0})
            break
        time.sleep(.25)
    else:
        raise AssertionError('Character completion did not expose its identified confirmation')
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        menus = session.tool('menu', {'action': 'list'})
        if not menus.get('messageBoxOpen'):
            session.state['lastClosedStartupModal'] = {'bodyText': modal['bodyText'],
                                                       'buttons': modal['buttons']}
            shown = (ui('GetBool', entry + '._visible') and ui('GetBool', entry + '.enabled')
                     if core else ui('GetInt', root + '.Mode') == 0)
            session.log('character-name-entry', shown=shown, menus=menus)
            if shown:
                break
            if not text_entry_requested:
                if menu not in menus.get('openMenus', []):
                    raise AssertionError('Character menu closed before verified name entry')
                # Stock VR may request SteamVR's headset keyboard. Use the
                # identified movie's own text-entry frontend instead; the native
                # confirmation already advanced the engine to its naming stage.
                if core:
                    ui('InvokeBool', root + '.ShowTextEntry', True)
                else:
                    ui('SetBool', root + '.bShowTextEntry', True)
                ui('InvokeInt', root + '.ShowTextEntryField', 0)
                text_entry_requested = True
                session.log('character-name-frontend-request', layout='core' if core else 'stock',
                            acceptedAsReadinessProof=False)
        time.sleep(.25)
    else:
        raise AssertionError('Character confirmation did not expose name entry')
    ui('SetString', entry + '.TextInputInstance.text', 'Autotest')
    if ui('GetString', entry + '.TextInputInstance.text') != 'Autotest':
        raise AssertionError('Character name write not confirmed; no accept sent')
    if core:
        ui('InvokeInt', entry + '.onAccept', 0)
    else:
        # Stock VR's NameEntry sprite has no onAccept implementation. Its
        # headset keyboard delivers the registered ChangeName delegate instead.
        # SKSE InvokeStringA passes positional values; the delegate's opaque
        # response id is followed by the one verified name argument.
        validate_description('UI', session.tool('papyrus', {'action': 'describe', 'script': 'UI'}),
                             'globalFunctions', {'InvokeStringA': ['string', 'string', 'string[]']})
        if menu not in session.tool('menu', {'action': 'list'}).get('openMenus', []) or \
                ui('GetInt', root + '.Mode') != 0 or \
                ui('GetString', entry + '.TextInputInstance.text') != 'Autotest':
            raise AssertionError('Stock name entry changed before its native delegate')
        ui('InvokeStringA', '_global.flash.external.ExternalInterface.call',
           ['ChangeName', 'autotest-name', 'Autotest'])
        session.log('character-stock-name-delegate', name='Autotest',
                    readinessProof=False, reason='Stock VR native keyboard name handler')
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        menus = session.tool('menu', {'action': 'list'})
        if menu not in menus.get('openMenus', []):
            session.log('character-creation-completed', name='Autotest', menus=menus)
            session.state['characterCreationCompleted'] = True
            return
        time.sleep(.25)
    raise AssertionError('Character menu remained open after one verified name acceptance')


def dismiss_navigation_gate(session, menus, attempted, deadline):
    """One native hide per known navigation menu; never answer arbitrary choices."""
    safe = {'Console', 'TweenMenu', 'Journal Menu', 'InventoryMenu', 'MagicMenu',
            'MapMenu', 'StatsMenu', 'FavoritesMenu'}
    if menus.get('messageBoxOpen') is not False: return False
    fields = ('alwaysOpen', 'pausesGame', 'modal', 'usesCursor', 'usesMenuContext', 'freezeFramePause')
    for row in menus.get('menuStates', []):
        name = row.get('name')
        if name not in safe or row.get('available') is not True: continue
        if any(type(row.get(key)) is not bool for key in fields): continue
        from .readiness_state import menus_block_gameplay, world_loaded, gameplay_ready
        if not menus_block_gameplay(dict(messageBoxOpen=False,openMenus=[name],menuStates=[row])):
            continue
        if name in attempted: raise AssertionError('Navigation menu persisted or reopened after one close: '+name)
        fresh = session.tool('menu', {'action':'list','includeFlags':True})
        if any(fresh.get(key) != menus.get(key) for key in ('openMenus','menuStates','messageBoxOpen')):
            return False
        if time.monotonic() >= deadline: return False
        attempted.add(name)  # Durable log records intent before one mutation, never replay.
        session.log('gameplay-navigation-recovery-request', menu=name, observed=fresh,
                    policy='native hide known navigation only; verify closure and quiet world before input')
        response = session.tool('menu', {'action':'close','name':name})
        session.log('gameplay-navigation-recovery-receipt', menu=name, response=response,
                    acceptedAsReadinessProof=False)
        end = min(time.monotonic()+3, deadline)
        while time.monotonic() < end:
            current = session.tool('menu', {'action':'list','includeFlags':True})
            if name not in current.get('openMenus', []):
                session.log('gameplay-navigation-recovery-closed', menu=name, menus=current)
                return True
            time.sleep(.1)
        raise AssertionError('Navigation menu did not close after one native request: '+name)
    return False


def wait_gameplay_ready(session, cell, new_game, deadline=None, lifecycle_poll=None, *, owned_modal=None):
    """Require a quiet startup interval; late menus reset readiness."""
    from .readiness_state import menus_block_gameplay, world_loaded, gameplay_ready
    deadline = min(time.monotonic() + 90, deadline) if deadline is not None else time.monotonic() + 90
    from .readiness_reads import ReadinessSession
    session = ReadinessSession(session, deadline)
    stable_since = None
    stable_cell = None
    character_seen = False
    navigation_attempts = set()
    while time.monotonic() < deadline:
        if lifecycle_poll is not None:
            lifecycle_poll()
        menus = session.tool('menu', {'action': 'list', 'includeFlags': True})
        if menus.get('messageBoxOpen'):
            if owned_modal is None or not owned_modal():
                startup_world.guard_fixture_modal(session)
            stable_since = None
            continue
        opened = set(menus.get('openMenus', []))
        if 'RaceSex Menu' in opened:
            if not new_game or character_seen:
                raise AssertionError('Unexpected or repeated character creation menu')
            character_seen = True
            complete_character_creation(session)
            stable_since = None
            continue
        scene = session.tool('inspect', {'kind': 'scene'})
        loaded = world_loaded(scene, cell)
        blocked = menus_block_gameplay(menus)
        if loaded and blocked and dismiss_navigation_gate(session, menus, navigation_attempts, deadline):
            stable_since = None
            continue
        ready = gameplay_ready(scene, menus, cell)
        session.log('gameplay-readiness-observation', scene=scene, menus=menus, ready=bool(ready))
        if ready:
            current_cell = (scene['cell']['editorId'], scene['cell'].get('formId'))
            if stable_since is None or (cell is None and current_cell != stable_cell):
                stable_since = time.monotonic()
                stable_cell = current_cell
            if time.monotonic() - stable_since >= 8:
                return scene, menus
        else:
            stable_since = None
        time.sleep(.5)
    raise AssertionError('Initialized gameplay is not ready after stable startup/menu checks')


def prepare_startup_screen(session, deadline=None):
    """Common application-start transition, also used by an owned game restart."""
    session.phase('gameplay-startup-screen', 35)
    from .readiness_reads import ReadinessSession
    end = min(time.monotonic()+35,deadline) if deadline is not None else time.monotonic()+35
    session = ReadinessSession(session, end)
    while True:
        scene = session.tool('inspect', {'kind': 'scene'})
        if scene.get('cell', {}).get('editorId') != 'VRPlayroom01':
            break
        if advance_calibration(session):
            break
        if time.monotonic() >= end:
            raise AssertionError('VR playroom did not expose the supported startup screen')
        time.sleep(.25)


def load_pinned_fixture(session, fixture, transition, *, startup_listener=False, probe_fixture=False):
    """Dispatch one pinned load and return only after the native world settles."""
    purpose = 'grip-probe' if probe_fixture else 'gameplay'
    key = 'probeFixtureLoadIntent' if probe_fixture else 'initialFixtureLoadIntent'
    session.phase(purpose + '-load-pinned-fixture', 120)
    if session.state.get(key) is not None:
        raise ValueError('Pinned fixture load was already requested for this stage; no replay')
    if session.state.get('fixture') != fixture or not session.state.get('testProfile'):
        raise ValueError('Pinned fixture lacks an owned profile copy')
    profile = Path(session.state['testProfile'])
    if session.state.get('bridgeOwnsProfile'):
        from .bridge_readiness import require_fixture
        require_fixture(session.state, fixture)
    elif probe_fixture:
        from .owned_saves import pair
        from .profile_cache import regular_tree

        regular_tree(profile)
        files = pair(profile / 'saves', fixture['saveStem'])
        if not files or any(files[ext]['sha256'] != fixture[ext + 'Sha256'] for ext in ('ess', 'skse')):
            raise ValueError('Owned grip fixture save pair differs from the pinned copy')
    else:
        from .fixture_files import verify

        verify(profile / 'saves', fixture['saveStem'], fixture)
    from .owned_saves import check_ack, check_load, load_request
    request = load_request(session.state, fixture['saveStem'], fixture=True)
    check_load(session.state, request, session.tool)
    intent = {'fixture': dict(fixture), 'game': dict(session.state['game']), 'request': request,
              'cursor': transition.record['cursorBefore'], 'requestAttempted': True,
              'transport': 'official game/load', 'acknowledged': False}
    session.state[key] = intent
    session.save()
    session.log('probe-fixture-load-intent' if probe_fixture else 'initial-fixture-load-intent', intent=intent)
    acknowledgement = session.tool('game', request)
    check_ack(request, acknowledgement)
    intent.update(acknowledged=True, receipt=acknowledgement)
    session.save()
    end = time.monotonic() + 90
    while time.monotonic() < end:
        if (not probe_fixture and session.state.get('configuration', {}).get('game_edition') == 'se'
                and session.state['configuration'].get('owned_fixture_confirmation')):
            from .fixture_confirmation import confirm_pending_fixture
            confirm_pending_fixture(session, end)
        if transition.fixture_loaded():
            session.log(purpose + '-fixture-loaded', events=transition.record['events'])
            break
        time.sleep(1)
    else:
        raise AssertionError('Common gameplay fixture did not finish loading')
    if startup_listener:
        session.wait_task_queue()
    session.phase(purpose + '-loaded-fixture-stabilization', 120)
    scene, _ = wait_gameplay_ready(session, None, False, lifecycle_poll=transition.read)
    session.log(purpose + '-fixture-stable', scene=scene)
    return scene


def prepare_vr_grip_cell(session, scenario):
    """Prepare the built-in mobility probe's distinct grip fixture after mobility."""
    from .initial_world import InitialWorld
    from .platform_client import PlatformClient
    from .readiness_state import world_loaded

    state = session.state
    if (scenario != state.get('scenario') or scenario.get('kind') != 'vr-mobility-probe'
            or scenario.get('physicalGrab') is not True or state.get('gameEdition') != 'vr'
            or state.get('probeFixtureTransition') or state.get('ownedLoadTransition')):
        raise ValueError('Only the VR mobility probe can prepare its grip fixture once')
    source_scene = vr_probe.require_probe_world(session, scenario)
    cell = 'QASmoke'
    fixture = scenario.get('fixture')
    if not fixture and scenario['cell'] == cell:
        session.phase('probe-fixture-verify-existing-cell', 120)
        wait_gameplay_ready(session, cell, False)
        PlatformClient(session, time.monotonic() + 5).guard_world()
        return cell

    if state.get('configuration', {}).get('vr_grip_fixture_transition') is not None:
        from .vr_grip_fixture import Transfer
        if fixture or scenario.get('startMode') != 'new-game':
            raise ValueError('The native VR grip fixture requires the owned New Game without a pinned save')
        transition = InitialWorld(session, 'cell', probe_fixture=True)
        session.phase('probe-fixture-destination', 120)
        deadline = time.monotonic() + 120
        transfer = Transfer(session, transition, source_scene, deadline)
        try:
            with fence_devbench(session):
                transfer.dispatch()
                scene, menus = wait_gameplay_ready(session, cell, False, deadline=deadline,
                                                   lifecycle_poll=transition.read)
                scene, menus = transfer.confirm(scene, menus)
            transition.complete(scene, menus, expected_cell=cell)
        except BaseException as error:
            try:
                transfer.failed(error)
            except Exception as recording_error:
                error.add_note('VR grip marker failure receipt could not be updated: ' + str(recording_error))
            raise
        return cell

    transition = InitialWorld(session, 'fixture' if fixture else 'cell', probe_fixture=True)
    loaded_scene = load_pinned_fixture(session, fixture, transition, probe_fixture=True) if fixture else None
    session.phase('probe-fixture-destination', 120)
    cursor = None
    if not world_loaded(loaded_scene, cell):
        startup_world.guard_fixture_modal(session)
        transition.read()
        cursor = transition.record['cursor']
        transition.record.update(cellRequest={'cell': cell, 'cursorBefore': cursor})
        session.save()
        session.tool('console', {'action': 'exec', 'command': 'coc ' + cell})
        startup_world.wait_test_cell(session, cell)
    scene, menus = wait_gameplay_ready(session, cell, False, lifecycle_poll=transition.read)
    if cursor is not None:
        transition.read()
        if not any(event['seq'] > cursor and event.get('topic') == 'scene.cellLoaded'
                   and isinstance(event.get('data'), dict) and event['data'].get('cell') == cell
                   for event in transition.record['events']):
            raise ValueError('Grip fixture transfer has no fresh native destination event')
    transition.complete(scene, menus, expected_cell=cell)
    return cell


def prepare_gameplay(session, scenario):
    """Resolve the declared initial state once, without knowing a subject mod."""
    cell = scenario.get('cell')
    fixture = scenario.get('fixture')
    new_game = scenario.get('startMode') == 'new-game'
    if not cell and not fixture and not new_game:
        raise AssertionError(INITIAL_WORLD_REQUIREMENT)
    platform_new_game = session.state.get('configuration', {}).get('se_new_game_ui') is True
    if platform_new_game:
        if session.state['configuration'].get('game_edition') != 'se' or fixture is not None:
            raise AssertionError('SE UI New Game requires the SE target without a save fixture')
        new_game = True
    if new_game and fixture is not None:
        raise AssertionError('New Game cannot load a save fixture')
    # The explicit SE route has listener-side Main Menu admission and its own
    # fenced UI-queue contract. Ordinary inspect/scene tasks may be paused there.
    fixture_boot = False
    if fixture and session.state.get('configuration', {}).get('game_edition') == 'se':
        from .se_startup import pinned_owned_fixture
        fixture_boot = pinned_owned_fixture(session)
    if fixture_boot:
        from .startup_ui import listener_baseline
        listener_baseline(session, session.state.get('seStartupAdmission', {}).get('cursor'))
    elif not platform_new_game:
        prepare_startup_screen(session)
    from .initial_world import InitialWorld
    initial = InitialWorld(session, 'fixture' if fixture else 'new-game' if new_game else 'cell')
    if new_game:
        start_new_game(session, cell)
        if platform_new_game:
            # Normal game-task/menu readiness remains mandatory after the
            # actual NEW lifecycle/world transition, before gameplay/fixture work.
            session.wait_task_queue()
        session.phase('gameplay-new-game-initial-world', 120)
        loaded_scene, _ = wait_gameplay_ready(session, None, True, lifecycle_poll=initial.read)
        if platform_new_game and initial.read() != ['newGame']:
            raise AssertionError('SE initialization lacks the actual native newGame lifecycle; no fixture cell transition or subject actions')
        session.log('gameplay-new-game-initial-world-ready', scene=loaded_scene,
                    requestedFixtureCell=cell, subjectStarted=False)
    if fixture:
        loaded_scene = load_pinned_fixture(session, fixture, initial, startup_listener=fixture_boot)
    session.phase('gameplay-world-ready', 120)
    startup_world.guard_fixture_modal(session)
    if cell:
        already_in_cell = ((fixture or new_game) and loaded_scene.get('playerLoaded') is True and
                           loaded_scene.get('cell', {}).get('editorId') == cell)
        if not already_in_cell:
            if session.state.get('configuration', {}).get('se_fixture_transition') is not None:
                if not platform_new_game or cell != 'QASmoke' or fixture:
                    raise AssertionError('Native fixture transfer requires the owned New Game QASmoke initialization')
                from .fixture_anchor import transition_to_anchor
                session.phase('gameplay-native-fixture-transfer', 45)
                transition_to_anchor(session, time.monotonic() + 30, initial.read)
                session.phase('gameplay-native-fixture-destination', 105)
                session.log('gameplay-fixture-cell-requested', cell=cell,
                            transport='native-marker-moveto', afterInitialNewGameWorld=True, subjectStarted=False)
            else:
                session.tool('console', {'action': 'exec', 'command': 'coc ' + cell})
                session.log('gameplay-fixture-cell-requested', cell=cell,
                            afterInitialNewGameWorld=bool(new_game), subjectStarted=False)
        elif already_in_cell:
            session.log('gameplay-cell-transition-skipped', cell=cell,
                        reason='initialized fixture/new game already loaded in declared cell')
        scene = startup_world.wait_test_cell(session, cell)
    else:
        scene = session.tool('inspect', {'kind': 'scene'})
    if startup_world.guard_fixture_modal(session):
        # New-game scripts may post their notification only after cell loading.
        # Re-read the world after answering a classified notification.
        scene = session.tool('inspect', {'kind': 'scene'})
    if session.state.get('fixtureTransition') is not None:
        session.phase('gameplay-native-fixture-stabilization', 135)
    scene, menus = wait_gameplay_ready(session, cell, False, lifecycle_poll=initial.read)
    transfer = session.state.get('fixtureTransition')
    if transfer is not None:
        if (transfer.get('recipe') != 'qasmoke-marker-moveto-v1' or transfer.get('status') != 'returned' or
                transfer.get('nativeCallbackReturned') is not True or transfer.get('game') != session.state.get('game') or
                cell != 'QASmoke' or scene.get('cell', {}).get('formId') != '0x00032AE7'):
            raise AssertionError('Native marker transfer lacks exact owned destination evidence')
        transfer.update(status='arrived', cellReadinessVerified=True, destinationScene=scene, destinationMenus=menus)
        session.save()
        session.log('fixture-transition-arrival-verified', snapshot=transfer)
    initial.complete(scene, menus)
    anchor = None
    if session.state.get('configuration', {}).get('se_fixture_anchor') is not None:
        if not platform_new_game or cell != 'QASmoke' or fixture:
            raise AssertionError('SE fixture anchor requires the owned New Game QASmoke initialization')
        from .fixture_anchor import prepare_anchor
        session.phase('gameplay-fixture-anchor', 45)
        anchor = prepare_anchor(session, time.monotonic() + 30)
        scene, menus = wait_gameplay_ready(session, cell, False, lifecycle_poll=initial.read)
    session.state['gameplayBootstrap'] = {'completed': True, 'cell': cell,
                                          'loadedFixture': bool(fixture), 'startMode': 'new-game' if new_game else scenario.get('startMode'),
                                          'startupSelection': 'platform' if platform_new_game else 'scenario',
                                          'scene': scene, 'menus': menus}
    if anchor is not None:
        session.state['gameplayBootstrap']['fixtureAnchor'] = anchor
    session.save()
    session.log('gameplay-ready', scene=scene, menus=menus)
