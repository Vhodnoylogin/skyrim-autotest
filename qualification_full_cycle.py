"""Static contract for the reviewed Skyrim Autotest full-cycle scenarios."""

import hashlib
import json
from pathlib import Path, PureWindowsPath
import re


CONTRACT = 'skyrim-autotest-full-cycle/1'

# Semantic JSON pins for Autotest 1b2319ec4e8c28748235e58f399c27c3f1ce3218,
# including the packaged_scenario('vr', direct_vive=True) variant.
CANONICAL_SCENARIOS = {
    'se': {'f06530395befcb272377ef09cf116a346d10cf5461255dbc42e2a567f12a632f'},
    'vr': {'c0fc940a337e29c69589a9dde930c6cfaf3eaeff4e6612793aac9de19dab3ea1',
           'ed13ad67719d962c6c6a9024a93c73fa7625c8b0f8cfcf87e1ecac7bdebc56a5'},
}

_VR_PHYSICAL_CHECKS = (
    'tracked left hand moves',
    'tracked right hand moves',
    'controller forward movement',
    'vanilla physical inventory pickup',
    'controller grip causes HIGGS grab',
    'owned reference remains held with button down',
    'controller release causes HIGGS drop',
    'released reference remains in the loaded world',
)

_PROFILE_FILES = ('modlist.txt', 'plugins.txt', 'loadorder.txt')
_INVALID_PROFILE_CHAR = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def effective_steps(scenario):
    return [*scenario.get('steps', ()), *scenario.get('postSteps', ())]


def testing_for(configuration, scenario):
    edition = configuration.get('game_edition')
    if not isinstance(edition, str) or edition not in CANONICAL_SCENARIOS:
        raise ValueError('Full-cycle qualification requires explicit game_edition se or vr')
    checks = []
    if edition == 'vr':
        checks.extend({'name': name, 'role': 'subject'} for name in _VR_PHYSICAL_CHECKS)
    for step in effective_steps(scenario):
        if step.get('assert'):
            checks.append({'name': step['name'], 'role': 'subject'})
        elif step.get('observe') is True:
            checks.append({'name': step['name'], 'role': 'tooling'})
    return {'start': {'kind': 'event', 'event': 'phase', 'name': 'start-skse'}, 'checks': checks}


def _scenario_digest(scenario):
    data = json.dumps(scenario, sort_keys=True, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def _profile_pins(order, configuration, order_path):
    profile = order.get('profile')
    if (not isinstance(profile, str) or not profile or profile.endswith(('.', ' '))
            or _INVALID_PROFILE_CHAR.search(profile) or PureWindowsPath(profile).is_reserved()):
        raise ValueError('Full-cycle qualification requires a safe source profile name')
    profiles_path = configuration.get('profiles')
    ini_path = configuration.get('mo2_ini')
    if (not isinstance(profiles_path, str) or not Path(profiles_path).is_absolute()
            or not isinstance(ini_path, str) or not Path(ini_path).is_absolute()
            or Path(ini_path).name.casefold() != 'modorganizer.ini'):
        raise ValueError('Full-cycle qualification requires absolute profiles and ModOrganizer.ini paths')
    profiles = Path(profiles_path).resolve()
    source = profiles / profile
    if source.resolve() != source:
        raise ValueError('Full-cycle qualification source profile cannot resolve to another path')
    required = {(source / name).resolve() for name in _PROFILE_FILES}
    required.add(Path(ini_path).resolve())
    base = Path(order_path).resolve().parent
    provided = {(base / item['path']).resolve() for item in order.get('inputs', [])}
    if not required <= provided:
        raise ValueError('Full-cycle qualification needs pins for source profile files and ModOrganizer.ini')


def validate(order, configuration, scenario, order_path):
    """Validate scope and declared evidence. Polygon checks the actual pinned bytes."""
    edition = configuration.get('game_edition')
    if (not isinstance(edition, str) or edition not in CANONICAL_SCENARIOS
            or _scenario_digest(scenario) not in CANONICAL_SCENARIOS[edition]):
        raise ValueError('Full-cycle qualification requires an exact reviewed scenario for its explicit edition')
    if order.get('gameEdition', edition) != edition:
        raise ValueError('Full-cycle qualification order and configuration editions differ')
    if order.get('testing') != testing_for(configuration, scenario):
        raise ValueError('Full-cycle qualification requires the exact testing boundary and check list')
    _profile_pins(order, configuration, order_path)
