"""One local owner-initiated return after an interactive handoff."""
import ctypes
import time

from . import native, owner_scene
from .fixture_actors import owned_world
from .platform import Backend


def _keys():
    # Poll only the documented chord. Never record general keyboard input.
    read = native.U.GetAsyncKeyState
    read.argtypes = [ctypes.c_int]
    read.restype = ctypes.c_short
    return tuple(bool(read(vk) & 0x8000) for vk in (0x11, 0x10, 0x79))


def _focused(game):
    focus = native.focus_owned(game, activate=False)
    return focus.get('focused') is True and focus.get('foreground', {}).get('pid') == game['pid']


def _sequence(bus, metadata, command=None):
    agent = metadata['agentInput']
    return bus.owner_input_sequence(agent['sessionId'], agent['binding'], metadata['channelIdentity'], command)


def require_new_input(bus, metadata, provenance):
    if (provenance['sessionId'] != metadata['agentInput']['sessionId']
            or _sequence(bus, metadata, provenance['commandId']) <= metadata['ownerReturn']['throughSequence']):
        raise ValueError('Movement requires fresh player input after control return')


class ReturnGesture:
    def __init__(self):
        self.reset()

    def reset(self):
        self.armed = False
        self.started = self.last = None
        self.held = False

    def _released(self, now, keys):
        if ((self.last is not None and now - self.last > .5)
                or (self.started is not None and now - self.started > 5)):
            self.reset()
        self.last = now
        if not any(keys):
            accepted = self.held
            self.reset()
            self.armed = True
            return accepted
        if self.armed and all(keys):
            if self.started is None:
                self.started = now
            self.held = now - self.started >= .6
        elif not self.held:
            self.started = None
        return False

    def poll(self, session, bus, metadata, end):
        hand = session.state.get('ownerSceneHandoff')
        if (not hand or metadata.get('ownerReturn') or metadata.get('mutationsPaused')
                or metadata.get('uncertainCommandIds') or hand.get('automationInputPaused') is not True
                or hand.get('controlScope') not in ('se-player', 'vr-virtual-input-neutral')):
            self.reset()
            return
        if not _focused(hand['game']):
            self.reset()
            return
        if not self._released(time.monotonic(), _keys()):
            return
        self.reset()
        backend = Backend(session, min(end, time.monotonic() + 8))
        try:
            world = owned_world(backend)
            if any(hand.get(k) != v for k, v in world.items()):
                raise ValueError('World changed after control handoff')
            _, cell = owner_scene._scene(backend)
            if cell != hand['cell']:
                raise ValueError('Return to the original scene before resuming')
            scope, neutral = owner_scene._neutral_input(backend, hand['edition'])
            if scope != hand['controlScope'] or owned_world(backend) != world:
                raise ValueError('Input route or owned world changed')
            if owner_scene._scene(backend)[1] != cell or not _focused(world['game']) or any(_keys()):
                raise ValueError('Scene or focus changed during control return')
            through = _sequence(bus, metadata)
            backend.remaining()
        except (ValueError, RuntimeError, OSError) as error:
            session.log('interactive-owner-return-refused', reason=str(error), handoffActionId=hand['actionId'])
            return
        receipt = dict(world, handoffActionId=hand['actionId'], cell=cell, controlScope=scope,
                       throughSequence=through, neutralInput=neutral, automationInputPaused=False,
                       source='local-ctrl-shift-f10-release')
        metadata['ownerReturn'] = receipt
        session.save()
        session.log('interactive-owner-returned', **receipt)
