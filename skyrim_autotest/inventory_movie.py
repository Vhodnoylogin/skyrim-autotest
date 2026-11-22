"""Identify the engine-resolved Inventory SWF and the open Scaleform movie URL."""

import re

from .restart_budget import digest


_RESOURCE = 'Interface/InventoryMenu.swf'
_SOURCE = 'bethesda-resource-stream'
_BYTE_LIMIT = 8 * 1024 * 1024
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_INPUT_ACTIONS = frozenset(('inventory-open', 'inventory-close', 'inventory-navigate-skyui',
                            'inventory-equip-selected', 'inventory-unequip-selected', 'inventory-consume-selected'))


def input_action(step):
    args = step.get('args', {})
    request = args.get('request', {})
    action = request.get('action')
    if (step.get('tool') == 'platform' and args.get('operation') == 'input.perform'
            and request.get('domain') == 'se-gameplay' and action in _INPUT_ACTIONS
            and (action not in ('inventory-open', 'inventory-close') or request.get('nativeUi') is True)):
        return action


def policy(value):
    if (type(value) is not dict or set(value) != {'sha256'} or type(value['sha256']) is not str
            or _SHA256.fullmatch(value['sha256']) is None):
        raise ValueError('inventory_movie requires one lowercase SHA-256 for the exact Inventory SWF')
    return dict(value)


def validate(raw, expected_sha256):
    inventory = raw.get('inventory') if type(raw) is dict else None
    if (type(inventory) is not dict or type(inventory.get('open')) is not bool
            or raw.get('contract') != 'devbench.inventory_menu' or type(raw.get('schemaVersion')) is not int
            or raw['schemaVersion'] != 1 or raw.get('phase') != 'skse_ui_task'
            or type(raw.get('sampleId')) is not int or raw['sampleId'] <= 0):
        raise ValueError('Inventory movie evidence requires an exact native UI sample')
    asset = raw.get('assetIdentity')
    if type(asset) is not dict or asset.get('status') != 'available':
        reason = asset.get('reason') if type(asset) is dict else None
        detail = f': {reason}' if type(reason) is str and len(reason) <= 128 and reason.isprintable() else ''
        raise ValueError('Inventory movie resolved resource is unavailable' + detail)
    if (set(asset) != {'status', 'resourcePath', 'source', 'sha256', 'bytes', 'movieUrl'}
            or asset['resourcePath'] != _RESOURCE or asset['source'] != _SOURCE
            or type(asset['sha256']) is not str or _SHA256.fullmatch(asset['sha256']) is None
            or type(asset['bytes']) is not int or not 0 < asset['bytes'] <= _BYTE_LIMIT):
        raise ValueError('Inventory movie resolved resource evidence has an incompatible schema')
    if asset['sha256'] != expected_sha256:
        raise ValueError('Inventory movie resolved resource SHA-256 differs from its pin')
    url = asset['movieUrl']
    if inventory['open']:
        if type(url) is not str or not 1 <= len(url) <= 256 or not url.isascii() or not url.isprintable():
            raise ValueError('Open Inventory has no bounded native Scaleform movie URL')
        path = url.replace('\\', '/').casefold()
        if path not in (_RESOURCE.casefold(), 'data/' + _RESOURCE.casefold()):
            raise ValueError('Open Inventory Scaleform movie URL differs from the pinned logical resource')
    elif url is not None:
        raise ValueError('Closed Inventory returned an open Scaleform movie URL')
    return {'sampleId': raw['sampleId'], 'open': inventory['open'], **asset}


def verify_action(result, action, expected_sha256, previous_sample):
    """Recheck the native observations retained alongside one action's reply."""
    gameplay = result.get('gameplay') if type(result) is dict else None
    if (type(gameplay) is not dict or gameplay.get('completed') is not True
            or gameplay.get('action') != action):
        raise ValueError('Inventory movie evidence lacks the completed requested action')

    def observation(value, opened, prior):
        if type(value) is not dict or type(value.get('menu')) is not dict:
            raise ValueError('Inventory action lacks its raw and projected movie observation')
        raw = value.get('providerObservation')
        checked = validate(raw, expected_sha256)
        menu = value['menu']
        if (digest(checked) != digest(menu.get('assetIdentity')) or checked['open'] is not opened
                or menu.get('open') is not opened or raw.get('worldPaused') is not opened
                or menu.get('worldPaused') is not opened or raw['inventory'].get('inputBlocked') is not False
                or type(menu.get('sampleId')) is not int or menu['sampleId'] != checked['sampleId']
                or checked['sampleId'] <= prior):
            raise ValueError('Inventory movie observation is stale or differs from the action evidence')
        return checked['sampleId']

    current = observation(result.get('beforeObservation'), action != 'inventory-open', previous_sample)
    if action == 'inventory-navigate-skyui':
        steps = result.get('inputSteps')
        if type(steps) is not list or len(steps) > 64 or any(type(step) is not dict for step in steps):
            raise ValueError('Inventory navigation lacks its bounded native input observations')
        for step in steps:
            current = observation(step.get('beforeDispatchObservation'), True, current)
            current = observation(step.get('after'), True, current)
    return observation(result.get('afterObservation'), action != 'inventory-close', current)
