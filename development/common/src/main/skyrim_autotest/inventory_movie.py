"""Identify the engine-resolved Inventory SWF and the open Scaleform movie URL."""

import re

from .semantic_companion import canonical_hash as digest


_RESOURCE = 'Interface/InventoryMenu.swf'
_SOURCE = 'bethesda-resource-stream'
_BYTE_LIMIT = 8 * 1024 * 1024
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_CELL_FORM = re.compile(r'0x[0-9A-F]{8}\Z')
_TRANSITIONS = frozenset(('inventory-open', 'inventory-close'))
_INPUT_ACTIONS = frozenset(('inventory-open', 'inventory-close', 'inventory-navigate-skyui',
                            'inventory-equip-selected', 'inventory-unequip-selected', 'inventory-consume-selected'))


def input_action(step):
    args = step.get('args', {})
    request = args.get('request', {})
    action = request.get('action')
    if (step.get('tool') == 'platform' and args.get('operation') == 'input.perform'
            and request.get('domain') == 'se-gameplay' and action in _INPUT_ACTIONS
            and (action not in _TRANSITIONS or request.get('nativeUi') is True)):
        return action


def policy(value):
    if (type(value) is not dict or set(value) != {'sha256'} or type(value['sha256']) is not str
            or _SHA256.fullmatch(value['sha256']) is None):
        raise ValueError('inventory_movie requires one lowercase SHA-256 for the exact Inventory SWF')
    return dict(value)


def _inventory_sample(raw):
    inventory = raw.get('inventory') if type(raw) is dict else None
    if (type(inventory) is not dict or type(inventory.get('open')) is not bool
            or raw.get('contract') != 'devbench.inventory_menu' or type(raw.get('schemaVersion')) is not int
            or raw['schemaVersion'] != 1 or raw.get('phase') != 'skse_ui_task'
            or type(raw.get('sampleId')) is not int or not 0 < raw['sampleId'] < 2**64):
        raise ValueError('Inventory movie evidence requires an exact native UI sample')
    return inventory


def _cell_form(raw):
    cell = raw.get('worldCellFormId')
    if type(cell) is not str or _CELL_FORM.fullmatch(cell) is None or cell == '0x00000000':
        raise ValueError('Native Inventory cell identity unavailable')
    return cell


def validate(raw, expected_sha256):
    inventory = _inventory_sample(raw)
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

    cell = None

    def observation(value, opened, prior):
        nonlocal cell
        if type(value) is not dict or type(value.get('menu')) is not dict:
            raise ValueError('Inventory action lacks its raw and projected movie observation')
        raw = value.get('providerObservation')
        checked = validate(raw, expected_sha256)
        menu = value['menu']
        current_cell = _cell_form(raw)
        if (cell is not None and current_cell != cell) or menu.get('worldCellFormId', current_cell) != current_cell:
            raise ValueError('Inventory movie observation changes or misstates the native cell')
        cell = current_cell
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


def verify_journal_samples(rows, result, action, returned_line, *, expected_sha256=None,
                           expected_cell=None, previous_sample=0):
    """Check all original Inventory responses scoped to the accepted action attempt."""
    if action not in _INPUT_ACTIONS:
        raise ValueError('Unknown Inventory action')
    complete = result.get('gameplay') if type(result) is dict else None
    if (type(complete) is not dict or complete.get('completed') is not True
            or complete.get('action') != action):
        raise ValueError('Inventory observations require the accepted action result')
    witnesses = [(result.get('beforeObservation'), action != 'inventory-open')]
    if action == 'inventory-navigate-skyui':
        steps = result.get('inputSteps')
        if type(steps) is not list or len(steps) > 64 or any(type(step) is not dict for step in steps):
            raise ValueError('Inventory navigation lacks its bounded native input observations')
        for step in steps:
            witnesses.extend(((step.get('beforeDispatchObservation'), True), (step.get('after'), True)))
    witnesses.append((result.get('afterObservation'), action != 'inventory-close'))

    samples = {}
    first_line = previous_line = gaps = 0
    previous_id = previous_sample
    cell = expected_cell
    for line, row in rows:
        if (type(line) is not int or not previous_line < line < returned_line
                or row.get('kind') != 'tool' or row.get('tool') != 'inventory_menu'):
            raise ValueError(f'Inventory journal has a failed or misplaced native response at line {line}')
        raw = row.get('result')
        try:
            if expected_sha256 is None:
                inventory = _inventory_sample(raw)
            else:
                validate(raw, expected_sha256)
                inventory = raw['inventory']
            current_cell = _cell_form(raw)
            paused = raw.get('worldPaused')
            if type(paused) is not bool or inventory.get('inputBlocked') is not False:
                raise ValueError('Native UI pause or input gate evidence unavailable')
            if cell is not None and current_cell != cell:
                raise ValueError('Observed Inventory cell changed')
            if action not in _TRANSITIONS and (inventory['open'] is not True or paused is not True):
                raise ValueError('Observed Inventory menu closed or UI pause inactive')
            sample_id = raw['sampleId']
            if sample_id <= previous_id:
                raise ValueError('Native Inventory sample IDs are not increasing')
        except ValueError as error:
            raise ValueError(f'Inventory journal line {line}: {error}') from error
        if not samples:
            first_line = line
        else:
            gaps += sample_id - previous_id - 1
        cell, previous_line, previous_id = current_cell, line, sample_id
        samples[sample_id] = (line, digest(raw))

    if len(samples) < 2:
        raise ValueError('Inventory journal lacks the native action boundary samples')
    previous_witness = previous_sample
    before_line = None
    for witness, opened in witnesses:
        raw = witness.get('providerObservation') if type(witness) is dict else None
        inventory = _inventory_sample(raw)
        sample_id = raw['sampleId']
        recorded = samples.get(sample_id)
        if (sample_id <= previous_witness or recorded is None or recorded[1] != digest(raw)
                or inventory['open'] is not opened or raw['worldPaused'] is not opened):
            raise ValueError('Inventory journal differs from a retained action sample')
        if before_line is None:
            before_line = recorded[0]
        previous_witness = sample_id
    if previous_witness != previous_id:
        raise ValueError('Inventory journal contains native reads after the retained final observation')
    return {'scope': 'recorded-action-samples', 'worldCellFormId': cell, 'sampleCount': len(samples),
            'firstSampleId': next(iter(samples)), 'lastSampleId': previous_id, 'unrecordedSampleIds': gaps,
            'firstLine': first_line, 'beforeLine': before_line, 'lastLine': previous_line,
            'openAndUiPausedAtAllSamples': action not in _TRANSITIONS, 'continuousPauseProven': False}
