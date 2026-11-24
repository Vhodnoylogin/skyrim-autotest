"""Static contract for the reviewed Skyrim Autotest full-cycle scenarios."""

import hashlib
import json
from pathlib import Path, PureWindowsPath
import re


CONTRACT = 'skyrim-autotest-full-cycle/1'
TIMED_VARIANT = 'native-timed-example'

# Semantic JSON pins for Autotest 1b2319ec4e8c28748235e58f399c27c3f1ce3218,
# including the packaged_scenario('vr', direct_vive=True) variant.
CANONICAL_SCENARIOS = {
    'se': {'f06530395befcb272377ef09cf116a346d10cf5461255dbc42e2a567f12a632f'},
    'vr': {'c0fc940a337e29c69589a9dde930c6cfaf3eaeff4e6612793aac9de19dab3ea1',
           'ed13ad67719d962c6c6a9024a93c73fa7625c8b0f8cfcf87e1ecac7bdebc56a5'},
}

# Semantic JSON pins for the opt-in timed appendix in Autotest a8907ce.
_TIMED_SCENARIOS = {
    'se': {'3402ba5d893bb225db21ae1557438d3abbb40a8a179af3816f71efbef035ea02'},
    'vr': {'166c822d30092ae36651fbb27374f16b41d338ccc8eb53a19a83c6cff7023e74',
           'aba2f16277e0cde7f6c7b7d3611577843a1073350ac88f661bad63a34d96e02d'},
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
_SHA256 = re.compile(r'[0-9a-f]{64}')
_DISPATCH_FIELDS = ('configurationSha256', 'scenarioPlanSha256', 'scenarioBytesSha256', 'executorSourceSha256')
_TIMED_FILES = {'dllSha256': PureWindowsPath('SKSE/Plugins/AutotestTimedActionExample.dll'),
                'scriptSha256': PureWindowsPath('Scripts/AutotestTimedExample.pex')}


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


def scenario_variant(edition, scenario):
    """Resolve proof gates from the frozen declaration."""
    if type(edition) is not str or edition not in CANONICAL_SCENARIOS or not isinstance(scenario, dict):
        return None
    digest = _scenario_digest(scenario)
    if digest in CANONICAL_SCENARIOS[edition]:
        return 'base'
    if digest in _TIMED_SCENARIOS[edition]:
        return TIMED_VARIANT
    return None


def timed_dispatch_pins(plan, proof):
    pins = proof.get('runInputPins')
    if (type(pins) is not dict or pins.keys() != {'schemaVersion', *_DISPATCH_FIELDS}
            or type(pins['schemaVersion']) is not int or pins['schemaVersion'] != 1
            or any(type(pins[field]) is not str or not _SHA256.fullmatch(pins[field])
                   for field in _DISPATCH_FIELDS)
            or pins['scenarioBytesSha256'] != plan['scenarioSha256']
            or pins['scenarioPlanSha256'] != _scenario_digest(plan['scenario'])):
        raise ValueError('Timed qualification requires exact normalized configuration, scenario and executor pins')
    return pins


def timed_input_receipt(plan, proof):
    timed_dispatch_pins(plan, proof)
    configuration = plan['configuration']
    timed = proof['qualificationInputs'].get('timedExample')
    if (not isinstance(timed, dict) or timed.keys() != {'manifestSha256', *_TIMED_FILES}
            or any(type(sha) is not str or not _SHA256.fullmatch(sha) for sha in timed.values())
            or sum(row['sha256'] == timed['manifestSha256'] for row in configuration.get('test_extensions', ())) != 1):
        raise ValueError('Timed qualification receipt lacks the pinned example manifest or staged file hashes')
    for field, target in _TIMED_FILES.items():
        staged = [row['sha256'] for row in configuration.get('staged_plugins', ())
                  if PureWindowsPath(row['destination']) == target]
        winners = [row for row in proof.get('vfsPlan', {}).get('files', ())
                   if PureWindowsPath(row['path']) == target]
        if (staged != [timed[field]] or len(winners) != 1 or winners[0].get('sha256') != timed[field]
                or PureWindowsPath(winners[0].get('real', '')) != PureWindowsPath(configuration['overwrite']) / target):
            raise ValueError('Timed qualification lacks its pinned staged VFS winner for ' + target.as_posix())


def dispatch_matches(review, pins):
    expected = {**pins, 'verifiedFields': list(_DISPATCH_FIELDS)}
    rows = [row for row in review['checks'] if row['name'] == 'dispatch-inputs']
    return len(rows) == 1 and rows[0].get('evidence') == expected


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
    if scenario_variant(edition, scenario) is None:
        raise ValueError('Full-cycle qualification requires an exact reviewed scenario for its explicit edition')
    if order.get('gameEdition', edition) != edition:
        raise ValueError('Full-cycle qualification order and configuration editions differ')
    if order.get('testing') != testing_for(configuration, scenario):
        raise ValueError('Full-cycle qualification requires the exact testing boundary and check list')
    _profile_pins(order, configuration, order_path)
