"""Shared world startup, bounded scene readiness and verified notification handoff."""
import json
import time
from . import legacy_adapters
from .session_guard import HTTPResponseError, ToolError
from .startup_ui import matches_ui


def wait_test_cell(session, cell):
    """Observe exact cell identity and late startup dialogs; never repeat coc."""
    end = time.monotonic() + 90
    stable_since = None
    attempts, retries = 0, 0
    last_error = None
    consecutive_server_errors = 0
    while time.monotonic() < end:
        # Notifications can open during save/coc transitions, before scene data
        # becomes readable. Classify them in the common executor, not in orders.
        menus = session.tool('menu', {'action': 'list'}, deadline=end)
        if menus.get('messageBoxOpen'):
            guard_fixture_modal(session)
            stable_since = None
            continue
        attempts += 1
        try:
            scene = session.tool('inspect', {'kind': 'scene'}, timeout=12, deadline=end)
        except Exception as error:
            diagnostic = (error.body if isinstance(error, HTTPResponseError) else str(error))
            if ('json.exception.type_error.316' in diagnostic or
                    'invalid UTF-8 in tool output' in diagnostic):
                session.log('bootstrap-scene-terminal', attempt=attempts,
                            reason='provider-text-serialization', error=str(error))
                raise
            # These are candidate readiness failures, not proof of a transient
            # server condition. They cannot pass unless stable scene data follows.
            retryable = (
                isinstance(error, HTTPResponseError) and
                error.route == 'api/tool/inspect' and
                error.status in (500, 502, 503, 504)) or (
                isinstance(error, ToolError) and error.tool == 'inspect' and
                error.args_value == {'kind': 'scene'} and
                error.result.get('ok') is False and
                error.result.get('outcome') == 'abandoned_before_start')
            if not retryable:
                raise
            consecutive_server_errors = (consecutive_server_errors + 1
                                         if isinstance(error, HTTPResponseError) and error.status == 500 else 0)
            if consecutive_server_errors >= 3:
                session.log('bootstrap-scene-terminal', attempt=attempts,
                            reason='persistent-server-error', error=str(error), body=error.body)
                raise
            stable_since = None
            retries += 1
            last_error = str(error)
            details = ({'status': error.status, 'route': error.route, 'body': error.body}
                       if isinstance(error, HTTPResponseError) else {'result': error.result})
            session.log('bootstrap-scene-retry', attempt=attempts, error=last_error,
                        remainingSeconds=max(0, end - time.monotonic()), **details)
        else:
            consecutive_server_errors = 0
            now = time.monotonic()
            session.log('bootstrap-scene', result=scene, attempt=attempts)
            if now > end:
                session.log('bootstrap-scene-timeout', attempts=attempts, retries=retries,
                            reason='response-after-deadline', lastError=last_error)
                raise TimeoutError('Test cell response arrived after readiness deadline')
            identity = scene.get('cell')
            matches = (isinstance(identity, dict) and scene.get('playerLoaded') is True and
                       any(isinstance(identity.get(key), str) and
                           identity[key].casefold() == cell.casefold() for key in ('editorId', 'formId')))
            if matches:
                if stable_since is None:
                    stable_since = now
                if now - stable_since > 4:
                    session.log('bootstrap-scene-ready', attempts=attempts, retries=retries)
                    return scene
            else:
                stable_since = None
        time.sleep(min(1, max(0, end - time.monotonic())))
    session.log('bootstrap-scene-timeout', attempts=attempts, retries=retries, lastError=last_error)
    raise AssertionError('Test cell readiness could not be verified within 90 seconds' +
                         ('; last readiness error: ' + last_error if last_error else ''))


def log_modal_queue(session, name):
    """Temporary read-only diagnostic; never an alternate way to answer a menu."""
    from . import modal_debug
    try:
        value = modal_debug.snapshot(session.state['game'])
    except Exception as error:
        value = {'available': False, 'reason': str(error), 'diagnosticOnly': True}
    session.log(name, result=value)
    return value


def accept_known_vr_modal(session, modal, answered_ids):
    """One deferred native menu answer after matching the notification and button."""
    from .api_contract import supports
    from .startup_ui import gfx_values, papyrus_ui, _integer
    menu, root = 'MessageBoxMenu', '_root.MessageMenu'
    batch = supports(getattr(session, 'state', {}), 'gfxBatch')
    ui = None if batch else papyrus_ui(session, menu)
    button = root + '.Buttons.Button0'
    fields = {'bodyText': ('GetString', root + '.Message.text'),
              'buttonCount': ('GetInt', root + '.MessageButtons.length'),
              'buttonText': ('GetString', button + '.ButtonText.text'),
              'buttonName': ('GetString', button + '._name'),
              'buttonDisabled': ('GetBool', button + '._disabled')}

    def read(items):
        if batch:
            return gfx_values(session.tool, menu, *(path for _, path in items))
        return [ui(method, path) for method, path in items]

    def lines(value):
        return value.replace('\r\n', '\n').replace('\r', '\n') if isinstance(value, str) else None
    end = time.monotonic() + 3
    while True:
        current = session.tool('menu', {'action': 'describe'})
        if current.get('bodyText') != modal['bodyText'] or current.get('buttons') != modal['buttons']:
            raise AssertionError('Startup modal changed during visible UI readiness; no answer sent')
        observed = dict(zip(fields, read(fields.values()), strict=True))
        observed['buttonCount'] = _integer(observed['buttonCount'])
        session.log('startup-modal-ui-identity', result=observed)
        coherent = (observed['buttonCount'] == 1 and observed['buttonName'] == 'Button0'
                    and observed['buttonDisabled'] is False
                    and matches_ui((lines(modal['bodyText']), modal['buttons'][0]),
                                   (lines(observed['bodyText']), observed['buttonText'])))
        if coherent or time.monotonic() >= end:
            break
        time.sleep(.1)
    current = session.tool('menu', {'action': 'describe'})
    if current.get('bodyText') != modal['bodyText'] or current.get('buttons') != modal['buttons']:
        raise AssertionError('Startup modal changed before deferred answer; input not sent')
    # DevBench1.25 documents index:0 as SKSE AddTask, distinct from synchronous
    # matchBody. ACK is retained only as a request; the caller verifies closure.
    before = log_modal_queue(session, 'startup-modal-native-queue-before')
    if before.get('available'):
        queued = before.get('queued', [])
        if not queued or queued[-1]['id'] in answered_ids:
            raise AssertionError('Startup notification identity missing or already answered; no replay')
        if queued[-1]['bodyText'] != modal['bodyText'] or queued[-1]['buttons'] != modal['buttons']:
            raise AssertionError('Native notification identity does not match described modal')
    if not coherent:
        previous = getattr(session, 'state', {}).get('lastClosedStartupModal', {})
        prior_buttons = previous.get('buttons')
        stale_known_view = (isinstance(prior_buttons, list) and 1 <= len(prior_buttons) <= 2
                           and observed['buttonCount'] == len(prior_buttons)
                           and observed['buttonName'] == 'Button0'
                           and observed['buttonDisabled'] is False)
        if stale_known_view:
            # A closed character confirmation has two buttons. Match every
            # retained label; a matching first button alone is insufficient.
            observed['buttonTexts'] = [observed['buttonText']]
            if len(prior_buttons) == 2:
                observed['buttonTexts'] += read([('GetString', root + '.Buttons.Button1.ButtonText.text')])
            stale_known_view = matches_ui((lines(previous.get('bodyText')), *prior_buttons),
                                          (lines(observed['bodyText']), *observed['buttonTexts']))
        if not stale_known_view or not before.get('available') or before.get('depth') != 1:
            raise AssertionError('Startup modal visible UI does not match classified single-button notification')
        # This operation answers native queue data, not the displayed movieclip.
        # Permit only a proved closed prior view and one exact current native box.
        session.log('startup-modal-stale-closed-view', previous=previous, displayed=observed,
                    native=before, answerTarget='single current native queue entry',
                    rendererQualified=False)
        fresh = session.tool('menu', {'action': 'describe'})
        again = log_modal_queue(session, 'startup-modal-native-target-recheck')
        if fresh.get('bodyText') != modal['bodyText'] or fresh.get('buttons') != modal['buttons'] or again != before:
            raise AssertionError('Native notification target changed before answer; no input sent')
    # This is a DevBench native queued answer, not OS keyboard/mouse input.
    # Foreground is irrelevant to its exact notification target and closure.
    # Keep all identity/replay guards and re-read immediately before mutation.
    session.log('startup-modal-native-answer-routing', foregroundRequired=False,
                route='owned DevBench native menu queue; no OS input')
    current = session.tool('menu', {'action': 'describe'})
    if current.get('bodyText') != modal['bodyText'] or current.get('buttons') != modal['buttons']:
        raise AssertionError('Startup modal changed before native answer; no answer sent')
    response = session.tool('menu', {'action': 'accept', 'index': 0})
    session.log('startup-modal-button-request', action='deferred native menu answer', index=0,
                body=modal['bodyText'], response=response, acceptedAsClosureProof=False)
    return before


def classify_startup_modal(session, modal):
    """Recognize notices, never choices about the subject mod."""
    if not isinstance(modal.get('buttons'), list) or len(modal['buttons']) != 1 or not isinstance(modal.get('bodyText'), str):
        return None
    if notice := legacy_adapters.startup_notice(modal['bodyText']):
        return notice
    # Realm overrides Skyrim.esm MQ101TempChooseSidesMessage (000947D2).
    # Verified MESG/DSD pairs, restricted to its fresh character-completed world.
    realm = {
        'You find yourself someplace unknown... Somewhere outside of time and space.': ['Begin'],
        'Вы очутились в неизвестном месте... Где-то вне времени и пространства.': ['Начать']}
    state = getattr(session, 'state', {})
    if (realm.get(modal.get('bodyText')) == modal.get('buttons')
            and type(modal.get('cancelIndex')) is int and modal['cancelIndex'] == -1 and state.get('newGameStarted')
            and state.get('characterCreationCompleted') and not state.get('gameplayBootstrap', {}).get('completed')
            and not state.get('realmStartupAcknowledged')):
        scene = session.tool('inspect', {'kind': 'scene'})
        if scene.get('playerLoaded') and scene.get('cell', {}).get('editorId') == 'RealmLorkhan':
            return 'realm-new-game-begin'
    return None


def accept_se_realm_modal(session, modal):
    """Answer the already classified SE Realm notice through its native menu."""
    fresh = session.tool('menu', {'action': 'describe'})
    if (fresh != modal or fresh.get('messageBoxOpen') is not True
            or modal.get('messageBoxOpen') is not True or type(fresh.get('cancelIndex')) is not int):
        raise AssertionError('SE Realm startup modal changed or is unavailable; no answer sent')
    session.log('startup-modal-native-answer-routing', foregroundRequired=False,
                route='owned SE DevBench menu describe and native accept')
    response = session.tool('menu', {'action': 'accept', 'index': 0})
    session.log('startup-modal-button-request', action='deferred native menu answer', index=0,
                body=modal['bodyText'], response=response, acceptedAsClosureProof=False)
    if (not isinstance(response, dict) or response.get('action') != 'accept'
            or type(response.get('index')) is not int or response['index'] != 0
            or response.get('queued') is not True):
        raise AssertionError('SE Realm native answer lacks a matching queue confirmation; no repeat')


def guard_fixture_modal(session):
    """A startup message can arrive after the first load-ready observation."""
    menus = session.tool('menu', {'action': 'list'})
    if not menus.get('messageBoxOpen'):
        return False
    answered_ids = set()
    for _ in range(8):  # Finite startup work; never repeat one notification id.
        modal = session.tool('menu', {'action': 'describe'})
        session.log('fixture-modal', result=modal)
        session.log('startup-waiting-for-input', menu='MessageBoxMenu',
                    bodyText=modal.get('bodyText'), buttons=modal.get('buttons'),
                    reason='Blocking dialog requires an answer; tool responsiveness is not gameplay readiness')
        classification = classify_startup_modal(session, modal)
        if classification is None:
            raise AssertionError('Fixture is gated by an unclassified modal: ' + json.dumps(modal))
        session.log('startup-modal-classified', classification=classification)
        se_realm = (classification == 'realm-new-game-begin'
                    and getattr(session, 'state', {}).get('configuration', {}).get('game_edition') == 'se')
        if se_realm:
            accept_se_realm_modal(session, modal)
            before = None
        else:
            before = accept_known_vr_modal(session, modal, answered_ids)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            current = session.tool('menu', {'action': 'list'})
            if se_realm:
                open_menus = current.get('openMenus')
                closed = (current.get('messageBoxOpen') is False and isinstance(open_menus, list)
                          and 'MessageBoxMenu' not in open_menus)
            else:
                closed = not current.get('messageBoxOpen')
            if closed:
                if not se_realm:
                    log_modal_queue(session, 'startup-modal-native-queue-after')
                session.log('fixture-modal-cleared', body=modal['bodyText'])
                if hasattr(session, 'state'):
                    session.state['lastClosedStartupModal'] = {'bodyText': modal['bodyText'],
                                                               'buttons': modal['buttons']}
                if classification == 'realm-new-game-begin':
                    session.state['realmStartupAcknowledged'] = True
                return True
            if before is not None and before.get('available'):
                after = log_modal_queue(session, 'startup-modal-native-queue-after')
                if after.get('available'):
                    old_ids = [x['id'] for x in before['queued']]
                    new_ids = [x['id'] for x in after['queued']]
                    if new_ids == old_ids[:-1] and after['depth'] == before['depth'] - 1:
                        answered_ids.add(old_ids[-1])
                        session.log('startup-notification-answered', notificationId=old_ids[-1],
                                    remainingDepth=after['depth'], menuStillOpen=True)
                        if new_ids:
                            break  # Different queued notification; classify it from scratch.
                    elif new_ids != old_ids:
                        raise AssertionError('Startup queue changed outside the single answered notification')
            time.sleep(.1)
        else:
            following = session.tool('menu', {'action': 'describe'})
            if not se_realm:
                log_modal_queue(session, 'startup-modal-native-queue-after')
            session.log('startup-modal-button-not-resolved', before=modal, after=following)
            raise AssertionError('Recognized fixture modal did not close: ' + json.dumps(following))
    raise AssertionError('Recognized startup notification queue exceeded bounded handling')
