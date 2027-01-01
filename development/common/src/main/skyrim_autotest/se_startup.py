"""SE startup admission using listener-side native events, before task requests."""
import time
from .world_events import MainMenuEvents
from .fixture_files import verify
from pathlib import Path
import re


def wait_main_menu(session, timeout=75):
    from . import native, transport
    from .session_guard import Blocked
    session.phase('se-native-startup-events', timeout + 5)
    end = time.monotonic() + timeout
    monitor = MainMenuEvents(0)
    samples = []
    while time.monotonic() < end:
        remaining = end - time.monotonic()
        game = session.state.get('game')
        if not game or not native.alive(game):
            raise Blocked('Owned SE identity unavailable during startup')
        health = transport.request(session.state['port'], 'api/health', timeout=min(3, remaining))
        if health.get('pid') != game['pid']:
            raise Blocked('SE startup health identity changed')
        remaining = end - time.monotonic()
        if remaining <= 0:
            break
        envelope = transport.request(session.state['port'], 'api/events?since=' + str(monitor.stream.position),
                                     timeout=min(3, remaining))
        try:
            monitor.observe(envelope)
        except ValueError as error:
            raise Blocked(f'SE startup event stream: {error}') from error
        cursor = monitor.stream.position
        sample = {'frame': health.get('frame'), 'cursor': cursor, 'head': monitor.stream.head,
                  'dataLoaded': monitor.loaded, 'mainMenuOpen': monitor.opened}
        if not samples or sample != samples[-1]:
            samples.append(sample)
            session.log('se-native-startup-observation', **sample)
        # A newer stream head is not yet observed evidence. Drain it first.
        if monitor.loaded and monitor.opened and monitor.stream.caught_up and time.monotonic() <= end:
            session.state['seStartupAdmission'] = {'completed': True, 'game': dict(game),
                'cursor': cursor, 'samples': samples,
                'basis': 'contiguous native dataLoaded and Main Menu; not gameplay readiness'}
            session.save()
            session.log('se-native-startup-admitted', cursor=cursor, gameplayReady=False)
            return
        time.sleep(min(.25, max(0, end - time.monotonic())))
    raise Blocked('SE dataLoaded/Main Menu startup events did not settle before deadline')


def pinned_owned_fixture(session):
    """Verify the declared local save before deferring pre-world task probes."""
    if session.state.get('configuration', {}).get('game_edition') != 'se':
        return False
    fixture = session.state.get('scenario', {}).get('fixture')
    if fixture is None:
        return False
    if (not isinstance(fixture, dict) or not re.fullmatch(r'[A-Za-z0-9_-]+', fixture.get('saveStem', ''))
            or any(not re.fullmatch(r'[0-9a-f]{64}', fixture.get(ext + 'Sha256', '')) for ext in ('ess', 'skse'))
            or session.state.get('configuration', {}).get('allow_owned_save_load') is not True):
        raise ValueError('Declared owned fixture lacks explicit save-load authority or exact source pins')
    directory = Path(session.state.get('ownedSaveDirectory', ''))
    if not directory.is_absolute():
        raise ValueError('Owned fixture save directory unavailable')
    if session.state.get('bridgeOwnsProfile'):
        from .bridge_readiness import require_fixture
        require_fixture(session.state, fixture)
        return True
    try:
        verify(directory, fixture['saveStem'], fixture)
    except (OSError, ValueError) as error:
        raise ValueError('Pinned owned fixture changed before startup: ' + str(error)) from error
    return True
