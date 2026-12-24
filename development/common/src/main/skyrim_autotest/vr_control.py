"""Observe an owned OpenVR publication separately from its in-game effect."""

from contextlib import contextmanager
import copy
import re
import time

from .session_guard import Blocked
from . import hardware


ACK_SECONDS = 2
_TOKEN = re.compile(r'[0-9a-f]{32}\Z')


def background(state):
    config = state.get('configuration', {})
    return (config.get('allow_background_physical_vr') is True
            and config.get('game_edition', 'vr') == 'vr' and 'vr_hardware' not in config
            and state.get('driverBackend') == 'file' and state.get('inputBackend') == 'driver')


def input_window(session, game, *, record=False):
    """Observe only. A virtual driver can deliver to the verified game in the background."""
    from . import native

    result = native.focus_owned(game, activate=False)
    allowed = background(session.state)
    if record:
        session.log('vr-routed-motion-focus', result=result, backgroundAllowed=allowed)
    return result.get('focused') is True or allowed


def _publication(receipt):
    row = receipt.get('publication') if type(receipt) is dict else None
    if (type(row) is not dict or type(row.get('version')) is not int or row['version'] != 2
            or any(type(row.get(key)) is not str or not _TOKEN.fullmatch(row[key]) for key in ('owner', 'command'))
            or any(type(row.get(key)) is not int for key in ('sequence', 'publishedTickMs', 'expiresTickMs'))
            or not 0 < row['sequence'] < 2**63
            or not 0 <= row['publishedTickMs'] < row['expiresTickMs'] < 2**64
            or not 1 <= row['expiresTickMs'] - row['publishedTickMs'] <= 5000):
        raise Blocked('Exact owned VR driver publication is unavailable')
    return row


def _accepted(receipt, publication):
    tick = receipt.get('acknowledgedTickMs')
    return (receipt.get('acknowledgedByDriver') is True and receipt.get('gameConsumptionProven') is False
            and receipt.get('protocolVersion') == 2 and receipt.get('command') == publication['command']
            and type(receipt.get('sequence')) is int and receipt['sequence'] == publication['sequence']
            and type(receipt.get('rolesUpdated')) is int and receipt['rolesUpdated'] == 7
            and type(receipt.get('errorRoles')) is int and receipt['errorRoles'] == 0
            and receipt.get('expired') is False and type(tick) is int
            and publication['publishedTickMs'] <= tick < publication['expiresTickMs']
            and isinstance(receipt.get('driverInstance'), str))


def _tool(session, args, deadline):
    return session.tool('driver', args, **({'deadline': deadline} if deadline is not None else {}))


def _wait(session, current, deadline, initial_driver, *, first=None, bounded=False):
    if first is None:
        first = _publication(current)
    while True:
        published = _publication(current)
        if (published['owner'] != first['owner'] or published['command'] != first['command']
                or published['sequence'] < first['sequence']
                or published['publishedTickMs'] < first['publishedTickMs']):
            raise Blocked('Owned VR command was replaced before its driver acknowledgement')
        if time.monotonic() >= deadline:
            raise Blocked('Owned VR command has no complete driver acknowledgement within its deadline')
        if _accepted(current, published) and hardware.tick_ms() < published['expiresTickMs']:
            if initial_driver is not None and current['driverInstance'] != initial_driver:
                raise Blocked('Owned VR driver process changed between controller transitions')
            return {'initialPublication': first, 'acknowledgedPublication': published, 'driverReceipt': current}
        if current.get('errorRoles'):
            raise Blocked('Owned VR driver reported a component update failure')
        if hardware.tick_ms() >= published['expiresTickMs']:
            raise Blocked('Owned VR frame expired before its driver acknowledgement')
        time.sleep(min(.03, max(0, deadline - time.monotonic())))
        if time.monotonic() < deadline:
            current = _tool(session, {'action': 'status'}, deadline if bounded else None)


class Control:
    """Manage the diagnostic's own frame publications and exact neutral release."""
    def __init__(self, session, *, deadline=None, release_deadline=None):
        self.session = session
        self.deadline = deadline
        self.release_deadline = deadline if release_deadline is None else release_deadline
        state = session.state
        qualified = state.get('vrDriverQualification', {}) if type(state) is dict else {}
        self.driver = qualified.get('driverReceipt', {}).get('driverInstance')
        self.latest = qualified.get('release', {}).get('acknowledgedPublication')
        self.attempted = False
        self.command = None
        self.release_receipt = None

    @staticmethod
    def _end(deadline):
        end = time.monotonic() + ACK_SECONDS
        return end if deadline is None else min(end, deadline)

    def observe_neutral(self, owner, command):
        end = self._end(self.deadline)
        current = _tool(self.session, {'action': 'status'}, end)
        receipt = _wait(self.session, current, end, self.driver, bounded=True)
        publication = receipt['acknowledgedPublication']
        if (publication['owner'] != owner or publication['command'] != command
                or receipt['driverReceipt'].get('controlsNeutral') is not True):
            raise Blocked('Current VR driver command is not the same owned neutral frame')
        self.latest = publication
        self.driver = receipt['driverReceipt']['driverInstance']
        self.session.log('vr-controller-neutral-anchor', **receipt)
        return receipt

    def _transition(self, request):
        releasing = request['action'] == 'release'
        deadline = self.release_deadline if releasing else self.deadline
        end = self._end(deadline)
        result = _tool(self.session, request, (end if releasing else deadline) if deadline is not None else None)
        published = _publication(result)
        neutral = request['action'] == 'release' or not hardware.active(request['frame'])
        if (result.get('published') is not True or result.get('controlsNeutral') is not neutral
                or (request['action'] == 'release' and result.get('released') is not True)):
            raise Blocked('VR driver publication does not confirm the requested control state')
        if self.latest is not None and (published['owner'] != self.latest['owner']
                                        or published['sequence'] <= self.latest['sequence']
                                        or published['command'] == self.latest['command']):
            raise Blocked('Next VR transition does not follow the owned publication lineage')
        self.latest = published
        receipt = _wait(self.session, result, end, self.driver, bounded=deadline is not None)
        if receipt['driverReceipt'].get('controlsNeutral') is not neutral:
            raise Blocked('Acknowledged VR publication has a different control state')
        self.latest = receipt['acknowledgedPublication']
        self.driver = receipt['driverReceipt']['driverInstance']
        self.session.log('vr-controller-transition', action=request['action'], **receipt)
        return receipt

    def publish(self, frame, hold_seconds):
        self.attempted = True
        self.release_receipt = None
        receipt = self._transition({'action': 'publish', 'holdSeconds': hold_seconds, 'frame': frame})
        self.command = receipt
        return receipt

    def confirm_current(self, deadline=None):
        cutoff = self.deadline if deadline is None else min(deadline, self.deadline or deadline)
        end = self._end(cutoff)
        current = _tool(self.session, {'action': 'status'}, end if cutoff is not None else None)
        # Check the status against the original command even after heartbeat renewal.
        receipt = _wait(self.session, current, end, self.driver, first=self.command['initialPublication'],
                        bounded=cutoff is not None)
        if receipt['acknowledgedPublication']['sequence'] < self.latest['sequence']:
            raise Blocked('Owned VR driver returned an earlier current publication')
        if receipt['driverReceipt'].get('controlsNeutral') is not self.command['driverReceipt']['controlsNeutral']:
            raise Blocked('Owned VR command changed its controller state')
        self.latest = receipt['acknowledgedPublication']
        self.session.log('vr-controller-command-current', **receipt)
        return receipt

    def release(self):
        if not self.attempted:
            return None
        self.attempted = False
        self.command = None
        self.release_receipt = self._transition({'action': 'release'})
        return self.release_receipt

    @contextmanager
    def scope(self):
        try:
            yield self
        except BaseException as error:
            try:
                self.release()
            except Exception as release_error:
                self.session.log('vr-controller-release-unverified', reason=str(release_error))
                error.add_note('Physical VR neutral release could not be verified: ' + str(release_error))
            raise
        else:
            self.release()


def qualify_probe(session, scenario):
    if (scenario.get('kind') not in ('vr-hand-probe', 'vr-mobility-probe')
            or session.state.get('inputBackend') != 'driver'):
        return
    session.phase('qualify-vr-physical-driver', 12)
    from .platform import Backend
    Backend(session, time.monotonic() + 5).guard_world()
    frame = copy.deepcopy(session.state.get('hardwareFrame'))
    if not frame or hardware.active(frame):
        raise Blocked('VR controller qualification requires an existing neutral owned frame')
    with Control(session).scope() as controller:
        result = controller.publish(frame, 2)
    result['release'] = controller.release_receipt
    session.state['vrDriverQualification'] = result
    session.save()
