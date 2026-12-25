"""Typed native readiness predicates shared by startup, actions and observations."""
import re

OFFICIAL_MENU_CONTRACT = 'official-menu-blockedBy'
OFFICIAL_BENIGN_MENUS = frozenset({'HUD Menu', 'Cursor Menu', 'Fader Menu', 'Mist Menu'})


def world_loaded(scene, expected_cell=None):
    if not isinstance(scene, dict) or not isinstance(scene.get('cell'), dict):
        return False
    cell = scene['cell'].get('editorId')
    return (scene.get('playerLoaded') is True and isinstance(cell, str)
            and re.fullmatch(r'[A-Za-z0-9_]+', cell) is not None
            and cell.casefold() != 'vrplayroom01' and (expected_cell is None or cell == expected_cell))


def menus_block_gameplay(observation, *, allowed=None, required=False):
    """Validate one native menu frame, optionally permitting one named menu.

    A targeted VR input requires its blocker in both native lists. An optional
    SE inventory transition checks the current state separately on the UI task.
    """
    if not isinstance(observation, dict) or observation.get('messageBoxOpen') is not False:
        return True
    names = observation.get('openMenus')
    official = observation.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT
    rows = observation.get('blockedBy', []) if official else observation.get('menuStates')
    if (not isinstance(names, list) or any(not isinstance(n, str) for n in names)
            or len(set(names)) != len(names) or not isinstance(rows, list)
            or any(not isinstance(r, dict) or not isinstance(r.get('name'), str) for r in rows)):
        return True
    listed = [r['name'] for r in rows]
    if required and (allowed not in names or listed.count(allowed) != 1):
        return True
    if official:
        return (bool(listed) and (allowed not in names or listed != [allowed])
                or any(n != allowed and n not in OFFICIAL_BENIGN_MENUS for n in names))
    if len(listed) != len(names) or set(listed) != set(names):
        return True
    fields = ('alwaysOpen', 'pausesGame', 'modal', 'usesCursor', 'usesMenuContext', 'freezeFramePause')
    for row in rows:
        if row.get('available') is not True:
            return True
        if required and row['name'] == allowed:
            continue
        if any(type(row.get(k)) is not bool for k in fields):
            return True
        if row['name'] != allowed and (
                row['name'] == 'Console' or row['pausesGame'] or row['modal'] or row['freezeFramePause']
                or not row['alwaysOpen'] and (row['usesCursor'] or row['usesMenuContext'])):
            return True
    return False


def gameplay_ready(scene, menus, expected_cell=None):
    return world_loaded(scene, expected_cell) and not menus_block_gameplay(menus)
