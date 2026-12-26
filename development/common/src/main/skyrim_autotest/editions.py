"""Explicit game targets; VR runtime resources never belong to a flat-game run."""
from pathlib import Path
import re

from .component_selection import HAS_SE, HAS_VR, require as require_component

INITIAL_WORLD_REQUIREMENT = 'Gameplay scenario requires an initial cell, pinned save or explicit New Game'

TARGETS = {
    'vr': {'executable': 'SkyrimVR.exe', 'loader': 'sksevr_loader.exe',
           'bridgeGame': 'SkyrimVR', 'runtimeDirectory': 'vr'},
    'se': {'executable': 'SkyrimSE.exe', 'loader': 'skse64_loader.exe',
           'bridgeGame': 'SkyrimSE', 'runtimeDirectory': 'se'},
}


def target(configuration):
    edition = configuration.get('game_edition', 'vr')
    if edition not in TARGETS:
        raise ValueError('game_edition must be vr or se')
    return dict(TARGETS[edition], edition=edition)


def runtime_candidates(configuration):
    """Explicit deployment discovery takes precedence over conventional paths."""
    files = configuration.get('devbench_runtime_files')
    if files:
        return [Path(p) for p in files]
    import os
    return [Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'devbench' /
            target(configuration)['runtimeDirectory'] / 'runtime.json',
            Path(configuration['overwrite']) / 'SKSE/Plugins/devbench/runtime.json']


def validate_mo2_loader(text, configuration):
    """Check the closed-manager launch configuration; never guess an entry name."""
    import configparser
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(text)
    entries = parser['customExecutables'] if parser.has_section('customExecutables') else {}
    matches = [key.split('\\', 1)[0] for key, value in entries.items()
               if key.endswith('\\title') and value == 'SKSE']
    if len(matches) != 1:
        raise ValueError('Exactly one registered SKSE executable is required')
    prefix = matches[0] + '\\'
    binary = Path(entries.get(prefix + 'binary', '')).resolve()
    cwd = Path(entries.get(prefix + 'workingdirectory', '')).resolve()
    game = Path(configuration['game']).resolve()
    if (binary != game / target(configuration)['loader'] or cwd != game
            or entries.get(prefix + 'arguments', '').strip()):
        raise ValueError('Registered SKSE must use this edition loader, exact game directory and no hidden arguments')
    return {'binary': str(binary), 'workingDirectory': str(cwd), 'arguments': ''}


def input_route(configuration, driver_backend=None, input_backend=None):
    hardware = 'vr_hardware' in configuration
    default = 'hardware' if hardware else ('file' if target(configuration)['edition'] == 'vr' else 'none')
    driver = default if driver_backend is None else driver_backend
    control = ('driver' if driver == 'file' else 'devbench') if input_backend is None else input_backend
    if hardware != (driver == 'hardware') or (hardware and control != 'devbench'):
        raise ValueError('Installed hardware selection must match vr_hardware and DevBench input')
    return driver, control


def validate_scenario(configuration, scenario, driver_backend, input_backend):
    edition = target(configuration)['edition']
    require_component(edition)
    if 'vr_virtual_calibration' in configuration and (edition, driver_backend, input_backend) != ('vr', 'file', 'driver'):
        raise ValueError('In-game calibration template requires virtual VR input')
    if ('vrMoveHold' in configuration.get('interactive_session', {})
            and (edition, driver_backend, input_backend) != ('vr', 'file', 'driver')):
        raise ValueError('vrMoveHold requires the Skyrim VR virtual OpenVR file adapter')
    if edition == 'vr' and 'ownerScene' in configuration.get('interactive_session', {}):
        expected = ('hardware', 'devbench') if 'vr_hardware' in configuration else ('file', 'driver')
        if (driver_backend, input_backend) != expected:
            raise ValueError('VR ownerScene requires owned installed SteamVR or the virtual OpenVR file adapter')
    from .game_wait import planned_hours as validate_game_waits
    validate_game_waits(scenario)
    if HAS_SE:
        from .engine_hit_witness import planned as validate_hit_witness
        validate_hit_witness(scenario, configuration)
        from .se_motion import planned as validate_motion_hold
        validate_motion_hold(scenario, configuration)
        from .se_look import planned as validate_gameplay_aim
        validate_gameplay_aim(scenario, configuration)
    from .inspect_dependencies import planned as validate_inspect_dependencies
    validate_inspect_dependencies(scenario, configuration)
    if configuration.get('se_fixture_anchor') is not None:
        if (edition != 'se' or configuration['se_fixture_anchor'] != 'qasmoke-west-navmesh-v1' or
                configuration.get('se_new_game_ui') is not True or
                scenario.get('cell') != 'QASmoke' or scenario.get('fixture')):
            raise ValueError('SE fixture anchor requires an explicit native New Game QASmoke scenario')
    if 'vr_grip_fixture_transition' in configuration:
        from .fixture_anchor import TRANSITION_RECIPE
        cell = scenario.get('cell')
        if ((edition, driver_backend, input_backend) != ('vr', 'file', 'driver')
                or configuration['vr_grip_fixture_transition'] != TRANSITION_RECIPE
                or scenario.get('kind') != 'vr-mobility-probe' or scenario.get('physicalGrab') is not True
                or scenario.get('startMode') != 'new-game' or scenario.get('fixture') is not None
                or not isinstance(cell, str) or not re.fullmatch(r'[A-Za-z0-9_]+', cell)
                or cell.casefold() == 'vrplayroom01'):
            raise ValueError('vr_grip_fixture_transition requires the VR file driver and an explicit '
                             'New Game mobility probe with physicalGrab:true and a named gameplay cell without a pinned save')
    steps = [*scenario.get('steps', []), *scenario.get('postSteps', [])]
    for step in steps:
        if step.get('tool') != 'platform':
            continue
        req = step['args'].get('request', {})
        if req.get('domain') == 'actor-fixture-visibility':
            from .native_session import settings
            policies = settings(configuration)
            if not policies.get('nativeBindings') or policies.get('npcPersistence') is not True:
                raise ValueError('Fixture visibility requires native bindings and NPC persistence')
        from .legacy_adapters import check_edition
        check_edition(req, edition)
        if edition == 'se' and (req.get('action') in ('place_fixture_reference_in_hand', 'tag_held_reference',
                                                     'observe_vr_hardware_pickup')
                                or req.get('observation') == 'hand.held_item'):
            raise ValueError('VR hand and controller requests require the Skyrim VR target')
    if HAS_VR:
        from . import vr_button, vr_hand_motion, vr_melee
        controller_actions = [step.get('args', {}).get('request', {}).get('action') for step in steps
                              if step.get('tool') == 'platform']
        if any(action in vr_button.ACTIONS for action in controller_actions):
            vr_button.require_backend(edition, driver_backend, input_backend)
        if any(action in (vr_hand_motion.ACTION, vr_melee.ACTION) for action in controller_actions):
            vr_hand_motion.require_backend(edition, driver_backend, input_backend)
        from .vr_hardware_pickup import planned as validate_hardware_pickup
        validate_hardware_pickup(configuration, scenario)
    if driver_backend == 'hardware':
        from .restart_budget import plan as restart_plan
        if restart_plan(scenario)['maximum']:
            raise ValueError('Installed hardware routing requires a cold attempt with no warm restart')
        if ('controller_start_positions_metres' in configuration
                or scenario.get('allowBackgroundVR') or scenario.get('activationHandStartupFixture')
                or scenario.get('kind') == 'vr-hand-probe'
                or any(s.get('tool') == 'driver' or
                       (s.get('tool') == 'platform' and s.get('args', {}).get('operation') == 'controller.perform')
                       for s in steps)):
            raise ValueError('Synthetic controller fixtures require the legacy virtual VR route')
    from .owned_saves import uses_owned_saves
    if uses_owned_saves(scenario):
        if configuration.get('allow_owned_save_load') is not True:
            raise ValueError('Scenario owned-save operations require allow_owned_save_load:true')
        if edition == 'vr' and not scenario.get('fixture'):
            from .native_session import settings
            if 'vr_save_mapping' in configuration:
                from .vr_save_mapping import staged_pins
                staged_pins(configuration['vr_save_mapping'])
            elif settings(configuration).get('npcPersistence') is not True:
                raise ValueError('VR owned-save operations require a pinned fixture or the native save mapping provider')
    if edition == 'vr':
        if any(step.get('tool') == 'platform' and step.get('args', {}).get('request', {}).get('domain') == 'se-gameplay'
               for step in steps):
            raise ValueError('The se-gameplay domain requires the Skyrim SE target')
        if any(step.get('tool') == 'platform' and step.get('args', {}).get('request', {}).get('inventoryEquipment') is True
               for step in steps):
            raise ValueError('Native Inventory equipment observation requires the Skyrim SE target')
        if scenario.get('kind') == 'vr-mobility-probe' and (driver_backend, input_backend) != ('file', 'driver'):
            raise ValueError('Mobility probe requires the physical file adapter')
        if scenario.get('kind') == 'vr-mobility-probe':
            from . import vr_pickup_binding
            if scenario.get('pickupBindingMode') == 'direct-vive-primary':
                vr_pickup_binding.require_fixture(configuration)
            elif vr_pickup_binding.is_staged(configuration):
                raise ValueError('Staged direct Vive pickup binding requires explicit pickupBindingMode')
    if any(step.get('tool') == 'native14' for step in steps):
        if edition != 'vr':
            raise ValueError('Native14 scenario reads require the VR target')
        from .legacy_adapters import require
        native14_policy = require('native14_live').configuration
        native14_policy(configuration.get('native14_live'))
    from .photography import validate_edition as validate_photography
    validate_photography(edition, steps, configuration.get('photography', {}),
                         staged_plugins=configuration.get('staged_plugins', ()),
                         inspect_dependencies=configuration.get('inspect_dependencies', {}))
    if edition != 'se':
        return
    if (scenario.get('kind') in ('vr-hand-probe', 'vr-mobility-probe') or
            scenario.get('allowBackgroundVR') or scenario.get('activationHandStartupFixture') or
            any(s.get('tool') == 'driver' for s in scenario.get('steps', []))):
        raise ValueError('VR controls/probes cannot run against Skyrim SE')
    if driver_backend != 'none' or input_backend != 'devbench':
        raise ValueError('Skyrim SE requires driver backend none and DevBench input')
    if any(s.get('tool') == 'platform' and s.get('args', {}).get('operation') == 'controller.perform'
           for s in scenario.get('steps', [])):
        raise ValueError('Physical VR controller operations cannot run against Skyrim SE')
    if configuration.get('se_new_game_ui'):
        if scenario.get('fixture') is not None:
            raise ValueError('SE UI New Game cannot substitute for a pinned save fixture')
        validate_initial_world(scenario)
    elif scenario.get('startMode') == 'new-game':
        raise ValueError('SE New Game UI is not qualified; use a declared cell or pinned save fixture')
    from .se_fixture_plan import plan as plan_se_fixtures
    return plan_se_fixtures(scenario)


def validate_initial_world(scenario):
    cell = scenario.get('cell')
    if not cell and not scenario.get('fixture') and scenario.get('startMode') != 'new-game':
        raise ValueError(INITIAL_WORLD_REQUIREMENT)
    if cell and cell.casefold() == 'vrplayroom01':
        raise ValueError('VRPlayroom01 is a startup screen, not a gameplay cell')
