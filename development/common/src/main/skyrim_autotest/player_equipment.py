"""Typed equipment facts from one owned DevBench player sample."""

import re

from .session_guard import devbench_endpoint, fence_devbench


OBSERVATION = 'player.equipment'
_WEAPON_STATES = {'sheathed', 'wantToDraw', 'drawing', 'drawn', 'wantToSheathe', 'sheathing'}


def _slot(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError('Invalid equipped form')
    form_id, form_type = value.get('formId'), value.get('formType')
    if (not isinstance(form_id, str) or not re.fullmatch(r'0x[0-9A-F]{8}', form_id)
            or form_id == '0x00000000' or not isinstance(form_type, str)
            or not re.fullmatch(r'[A-Z0-9_]{4}', form_type)):
        raise ValueError('Invalid equipped form identity')
    return {'formId': form_id, 'formType': form_type}


def observe(backend):
    from .initial_world import guard_checkpoint

    session = backend.s
    with fence_devbench(session):
        before = guard_checkpoint(backend)
        raw = backend.call('inspect', {'kind': 'player'})
        after = guard_checkpoint(backend)
        devbench_endpoint(session)
        backend.remaining()
        if (after != dict(before, cursor=after['cursor']) or after['cursor'] < before['cursor']):
            raise ValueError('Owned player equipment world changed while reading')

    if not isinstance(raw, dict) or raw.get('playerLoaded') is not True:
        raise ValueError('Loaded player equipment is unavailable')
    slots, hands = raw.get('equipped'), raw.get('hands')
    if not isinstance(slots, dict) or not {'left', 'right', 'ammo'} <= slots.keys():
        raise ValueError('Complete equipped slots are unavailable')
    state = hands.get('weaponState') if isinstance(hands, dict) else None
    if not isinstance(state, str) or state not in _WEAPON_STATES:
        raise ValueError('Native weapon state is unavailable')
    drawn = state == 'drawn'
    if hands.get('weaponSettledDrawn') is not drawn:
        raise ValueError('Native settled weapon state disagrees with the observed state')
    equipment = {name: _slot(slots[name]) for name in ('left', 'right', 'ammo')}
    equipment.update(worldGeneration=after['worldGeneration'], weaponState=state,
                     settledDrawn=drawn, settledSheathed=state == 'sheathed')
    return {'playerEquipment': equipment, 'providerObservation': raw}
