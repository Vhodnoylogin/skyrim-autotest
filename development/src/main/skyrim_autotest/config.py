"""Explicit external configuration; no project or machine-specific path provider."""
from __future__ import annotations
from copy import deepcopy
import json
import os
from pathlib import Path, PureWindowsPath
import re
import math

SCHEMA = 1

def default_runtime():
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/share"))) / "Skyrim Autotest"

class ConfigurationError(ValueError):
    def __init__(self, *args, diagnostic=None):
        super().__init__(*args)
        self.diagnostic = diagnostic


def _field_error(field, code, reason, **details):
    return ConfigurationError(f'{field} {reason}', diagnostic={'field': field, 'code': code, **details})


def validate_staged_rows(plugins):
    """Report malformed staging declarations before consulting the environment."""
    if not isinstance(plugins, list):
        raise _field_error('staged_plugins', 'invalid-type', 'must be an array')
    fields = {'source', 'destination', 'sha256'}
    for index, plugin in enumerate(plugins):
        row = f'staged_plugins[{index}]'
        if not isinstance(plugin, dict):
            raise _field_error(row, 'invalid-type', 'must be an object')
        if plugin.keys() != fields:
            missing = sorted(fields - plugin.keys())
            unexpected = sorted({key if isinstance(key, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,63}', key)
                                 else '<nonstandard field name>' for key in plugin.keys() - fields})
            problems = []
            if missing:
                problems.append('missing fields ' + ', '.join(missing))
            if unexpected:
                problems.append('unexpected fields ' + ', '.join(unexpected))
            raise _field_error(row, 'invalid-fields', 'has ' + ' and '.join(problems),
                               missingFields=missing, unexpectedFields=unexpected)
        for name in ('source', 'destination', 'sha256'):
            if not isinstance(plugin[name], str):
                raise _field_error(f'{row}.{name}', 'invalid-type', 'must be a string')
        source, destination = plugin['source'], plugin['destination']
        if not source or '\0' in source:
            raise _field_error(f'{row}.source', 'invalid-value', 'must be a nonempty file path')
        target = PureWindowsPath(destination)
        if (not destination or '\0' in destination or target.is_absolute() or target.drive
                or destination.startswith(('/', '\\')) or any(
                    part in ('..', '.') for part in destination.replace('\\', '/').split('/'))):
            raise _field_error(f'{row}.destination', 'invalid-value', 'must stay under overwrite')
        if not re.fullmatch(r'[0-9a-f]{64}', plugin['sha256']):
            raise _field_error(f'{row}.sha256', 'invalid-value', 'must be a lower-case SHA-256 digest')
    return plugins

class Paths:
    def __init__(self):
        self.value = {"schemaVersion": 1, "runtime": str(default_runtime())}
    def __getattr__(self, key):
        if key == "local":
            return self.runtime
        if key in self.value:
            value = self.value[key]
            return Path(value) if key in PATH_KEYS and value else value
        raise ConfigurationError("Configure required field: " + key)
    def snapshot(self):
        result = dict(self.value)
        if 'subject_reads' in result:
            result['subject_reads'] = deepcopy(result['subject_reads'])
        return result

PATH_KEYS = {"runtime", "mo2", "mo2_exe", "mo2_ini", "game", "mods", "profiles", "overwrite", "bridge_token", "openvr_paths", "skse_logs", "fixture_dir", "steam_exe", "root_builder_data"}
REQUIRED = {"runtime", "mo2", "game", "mods", "profiles", "overwrite", "bridge_token", "openvr_paths", "skse_logs"}
P = Paths()

def configure(value, base=None):
    if type(value) is not dict or type(value.get("schemaVersion")) is not int or value["schemaVersion"] != SCHEMA:
        raise ConfigurationError("Configuration needs schemaVersion 1")
    from .component_selection import require
    from .editions import target
    try:
        selected = target(value)
        required_components = [selected['edition']]
        if 'interactive_session' in value:
            required_components.append('semi-test')
        require(*required_components)
    except (ValueError, TypeError) as error:
        raise ConfigurationError(str(error)) from error
    required = REQUIRED - ({'openvr_paths'} if selected['edition'] == 'se' else set())
    missing = sorted(k for k in required if not value.get(k))
    if missing:
        raise ConfigurationError("Missing configuration fields: " + ", ".join(missing))
    unknown = set(value) - PATH_KEYS - {"schemaVersion", "game_edition", "bridge_port", "required_mods", "extra_files", "collected_files", "staged_plugins", "vfs_pins", "plugin_order_pins", "devbench_runtime_files", "controller_start_positions_metres", "allow_background_physical_vr", "reuse_test_profile", "allow_owned_save_load", "physical_grip_geometry", "native_runtime_fixtures", "subject_state_bindings", "allow_steam_client_restart", "boundary_collection", "fixture_actor_allowlist", "fixture_actor_base_allowlist", "photography", "native14_live", "root_builder", "root_builder_passive", "se_new_game_ui", "se_shutdown", "vr_shutdown", "vr_grip_fixture_transition", "se_fixture_anchor", "se_fixture_transition", "crash_capture", "interactive_session", "native_session", "copied_profile_mods", "owned_fixture_confirmation", "test_extensions", "subject_reads", "engine_hit_witness", "inspect_dependencies", "vr_process_custody", "vr_save_mapping", "se_motion", "se_look", "inventory_movie", "vr_hardware", "vr_hardware_pickup", "vr_virtual_calibration"}
    if unknown:
        raise ConfigurationError("Unknown configuration fields: " + ", ".join(sorted(unknown)))
    plugins = validate_staged_rows(value.get('staged_plugins', []))
    base = Path(base or Path.cwd()).resolve()
    result = dict(value)
    result['game_edition'] = selected['edition']
    if 'vr_hardware' in result:
        from .vr_hardware import policy
        if selected['edition'] != 'vr' or not result.get('vr_process_custody'):
            raise ConfigurationError('Installed hardware routing requires VR with exact SteamVR custody')
        if result.get('allow_steam_client_restart'):
            raise ConfigurationError('Installed hardware routing cannot use the staged-driver Steam restart')
        try:
            result['vr_hardware'] = policy(result['vr_hardware'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    if 'vr_hardware_pickup' in result:
        from .vr_hardware_pickup import policy
        if 'vr_hardware' not in result:
            raise ConfigurationError('Physical VR pickup requires the installed hardware SteamVR route')
        try:
            result['vr_hardware_pickup'] = policy(result['vr_hardware_pickup'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    if 'inventory_movie' in result:
        from .inventory_movie import policy as inventory_movie_policy
        if selected['edition'] != 'se':
            raise ConfigurationError('Inventory movie identity requires the SE target')
        try:
            result['inventory_movie'] = inventory_movie_policy(result['inventory_movie'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    if 'vr_process_custody' in result:
        from .vr_process_custody import Refused, configuration as custody_configuration
        if selected['edition'] != 'vr':
            raise ConfigurationError('SteamVR process custody requires the VR target')
        try:
            result['vr_process_custody'] = custody_configuration(result['vr_process_custody'])
        except (Refused, OSError, ValueError) as error:
            raise ConfigurationError(str(error)) from error
    if 'engine_hit_witness' in result:
        from .engine_hit_witness import policy as hit_policy
        if selected['edition'] != 'se':
            raise ConfigurationError('Engine hit witness configuration is an SE candidate')
        try:
            result['engine_hit_witness'] = hit_policy(result['engine_hit_witness'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    motion_pins = {}
    if 'se_motion' in result:
        from .se_motion import staged_pins
        if selected['edition'] != 'se':
            raise ConfigurationError('SE movement hold configuration requires the SE target')
        try:
            motion_pins = staged_pins(result['se_motion'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    look_pins = {}
    if 'se_look' in result:
        from .se_look import staged_pins as look_staged_pins
        if selected['edition'] != 'se':
            raise ConfigurationError('Native SE gameplay aim requires the SE target')
        try:
            look_pins = look_staged_pins(result['se_look'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
        host = look_pins['devbench.dll']
        if (motion_pins and motion_pins['devbench.dll'] != host
                or 'engine_hit_witness' in result and result['engine_hit_witness']['devbenchSha256'] != host):
            raise ConfigurationError('SE gameplay aim and the other SE input witnesses require the same DevBench pin')
    if 'subject_reads' in result:
        from .subject_reads import validate_config
        try:
            result['subject_reads'] = deepcopy(result['subject_reads'])
            validate_config(result)
        except (TypeError, ValueError) as error:
            raise ConfigurationError(str(error)) from error
    if 'test_extensions' in result:
        from .test_extension import pin_paths
        try:
            result['test_extensions'] = pin_paths(result['test_extensions'], base)
        except (ValueError, OSError, RuntimeError) as error:
            raise ConfigurationError(str(error)) from error
    if 'inspect_dependencies' in result:
        from .inspect_dependencies import policy as inspect_policy
        try:
            result['inspect_dependencies'] = inspect_policy(result['inspect_dependencies'])
        except (TypeError, ValueError) as error:
            raise ConfigurationError(str(error)) from error
    if 'copied_profile_mods' in result:
        from .copied_profile import validate as validate_copied_profile
        if selected['edition'] != 'se' or result.get('reuse_test_profile'):
            raise ConfigurationError('Explicit copied-profile mod composition requires a cold-owned SE profile')
        try:
            result['copied_profile_mods'] = validate_copied_profile(result['copied_profile_mods'])
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid copied-profile mod composition: ' + str(error)) from error
    if 'crash_capture' in result:
        if selected['edition'] != 'se':
            raise ConfigurationError('Crash capture currently requires the SE target')
        from .crash_capture import validate_config as validate_crash_capture
        try:
            result['crash_capture'] = validate_crash_capture(result['crash_capture'])
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid crash capture policy: ' + str(error)) from error
    if 'native_session' in result:
        from .native_session import settings as native_settings
        try:
            result['native_session'] = native_settings(result)
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid native-session policy: ' + str(error)) from error
    if 'interactive_session' in result:
        from .interactive import validate as validate_interactive
        try:
            result['interactive_session'] = validate_interactive(result['interactive_session'])
            if result['interactive_session'].get('seMoveHold') and not motion_pins:
                raise ValueError('seMoveHold requires the pinned SE movement policy')
            if 'vrMoveHold' in result['interactive_session'] and selected['edition'] != 'vr':
                raise ValueError('vrMoveHold requires the VR target')
            capture = result['interactive_session'].get('ownerScene', {}).get('capture')
            if selected['edition'] != 'vr' and capture:
                from .capture_events import VR_PNG_PROVIDER

                if capture['provider'].casefold() == VR_PNG_PROVIDER:
                    raise ValueError('autotest-vr-png requires the VR target')
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid interactive-session policy: ' + str(error)) from error
    if any('npcPersistenceRoster' in result.get(key, {}) for key in ('native_session', 'interactive_session')) and selected['edition'] != 'se':
        raise ConfigurationError('Generic NPC persistence requires the explicit SE target')
    if 'owned_fixture_confirmation' in result:
        if selected['edition'] != 'se' or result.get('allow_owned_save_load') is not True:
            raise ConfigurationError('Owned fixture confirmation requires explicit SE owned-save loading')
        from .fixture_confirmation import validate_policy
        try:
            result['owned_fixture_confirmation'] = validate_policy(result['owned_fixture_confirmation'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    if 'se_shutdown' in result:
        if selected['edition'] != 'se' or result['se_shutdown'] not in ('window-close-v1', 'main-menu-v1', 'console-qqq'):
            raise ConfigurationError('se_shutdown requires explicit SE window-close-v1, main-menu-v1 or console-qqq')
        if result['se_shutdown'] == 'main-menu-v1' and look_pins:
            from .se_camera import MODULE as camera_module
            camera_pin = look_pins.get(camera_module.casefold())
            camera_destination = PureWindowsPath('SKSE/Plugins') / camera_module
            if not camera_pin or not any(PureWindowsPath(plugin['destination']) == camera_destination
                                         and plugin['sha256'] == camera_pin for plugin in plugins):
                raise ConfigurationError('SE menu exit with se_look requires a pinned staged camera observer DLL')
    if 'vr_shutdown' in result and (
            selected['edition'] != 'vr' or result['vr_shutdown'] not in ('console-qqq-grace-v1', 'main-menu-v1')):
        raise ConfigurationError('vr_shutdown requires VR console-qqq-grace-v1 or main-menu-v1')
    if 'vr_virtual_calibration' in result:
        from . import virtual_calibration
        try:
            virtual_calibration.read(result)
        except (OSError, ValueError) as error:
            raise ConfigurationError(str(error)) from error
    if 'vr_grip_fixture_transition' in result:
        from .fixture_anchor import TRANSITION_RECIPE
        if (selected['edition'] != 'vr' or result['vr_grip_fixture_transition'] != TRANSITION_RECIPE):
            raise ConfigurationError(f'vr_grip_fixture_transition requires VR {TRANSITION_RECIPE}')
    if 'se_new_game_ui' in result:
        if type(result['se_new_game_ui']) is not bool or selected['edition'] != 'se':
            raise ConfigurationError('se_new_game_ui is an explicit SE-only boolean startup policy')
    if 'se_fixture_anchor' in result:
        if (result['se_fixture_anchor'] != 'qasmoke-west-navmesh-v1' or
                selected['edition'] != 'se' or result.get('se_new_game_ui') is not True):
            raise ConfigurationError('se_fixture_anchor requires the explicit SE New Game route and qasmoke-west-navmesh-v1')
    if 'se_fixture_transition' in result:
        if (result['se_fixture_transition'] != 'qasmoke-marker-moveto-v1' or
                selected['edition'] != 'se' or result.get('se_new_game_ui') is not True or
                result.get('se_fixture_anchor') != 'qasmoke-west-navmesh-v1'):
            raise ConfigurationError('se_fixture_transition requires the explicit native SE New Game and QASmoke anchor recipe')
    if 'root_builder' in result:
        from .root_builder import configuration
        try:
            result['root_builder'] = configuration(result['root_builder'])
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid Root Builder policy: ' + str(error)) from error
        if not result.get('root_builder_data') or selected['edition'] != 'vr' or result.get('reuse_test_profile'):
            raise ConfigurationError('Explicit Root Builder requires VR, root_builder_data and a cold-owned MO2 profile')
    if 'root_builder_passive' in result:
        from .root_builder_passive import configuration as passive_configuration
        try:
            result['root_builder_passive'] = passive_configuration(result['root_builder_passive'])
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid passive Root Builder policy: ' + str(error)) from error
        if selected['edition'] != 'se' or result.get('root_builder') or result.get('root_builder_data') or result.get('reuse_test_profile'):
            raise ConfigurationError('Passive Root Builder requires separate cold-owned SE mode without root deployment')
    if 'native14_live' in result:
        if selected['edition'] != 'vr':
            raise ConfigurationError('Native14 observations require the VR target')
        from .native14_live import configuration
        try:
            result['native14_live'] = configuration(result['native14_live'])
        except (ValueError, TypeError, KeyError) as error:
            raise ConfigurationError('Invalid native14 observation policy: ' + str(error)) from error
    if selected['edition'] == 'se' and (result.get('root_builder_data') or result.get('reuse_test_profile')):
        raise ConfigurationError('SE Root Builder and borrowed/reusable MO2 profiles need separate qualification; keep them disabled')
    if selected['edition'] == 'se' and any(result.get(k) for k in (
            'controller_start_positions_metres', 'physical_grip_geometry',
            'allow_background_physical_vr', 'allow_steam_client_restart')):
        raise ConfigurationError('Skyrim SE must not configure VR controls or SteamVR recovery')
    if 'photography' in result:
        from .photography import configuration
        try:configuration(result['photography'], selected['edition'])
        except (ValueError,TypeError,KeyError) as error:raise ConfigurationError('Invalid photography configuration: '+str(error)) from error
    if 'fixture_actor_base_allowlist' in result:
        from .actor_scene import selector
        allowed=result['fixture_actor_base_allowlist']
        try:
            if not isinstance(allowed,list) or len(allowed)>16:raise ValueError('At most16 explicit NPC bases required')
            keys=[selector(v) for v in allowed]
            if len(set(keys))!=len(keys):raise ValueError('Duplicate NPC bases')
        except (ValueError,TypeError,AttributeError) as error:raise ConfigurationError('Invalid fixture NPC base allowlist: '+str(error)) from error
    if 'fixture_actor_allowlist' in result:
        from .actor_scene import selector
        allowed=result['fixture_actor_allowlist']
        try:
            if not isinstance(allowed,list) or len(allowed)>16:raise ValueError('At most16 explicit fixture actors required')
            keys=[selector(v) for v in allowed]
            if len(set(keys))!=len(keys):raise ValueError('Duplicate fixture actors')
        except (ValueError,TypeError,AttributeError) as error:
            raise ConfigurationError('Invalid fixture actor allowlist: '+str(error)) from error
    if 'boundary_collection' in result:
        from .boundary_collection import validate as validate_collection
        try:
            validate_collection(result['boundary_collection'])
        except (ValueError, TypeError, AttributeError, KeyError) as error:
            raise ConfigurationError('Invalid boundary collection: ' + str(error)) from error
    if 'allow_steam_client_restart' in result and type(result['allow_steam_client_restart']) is not bool:
        raise ConfigurationError('allow_steam_client_restart must be boolean')
    if result.get('allow_steam_client_restart') and (not isinstance(result.get('steam_exe'), str) or not result['steam_exe'] or Path(result['steam_exe']).name.lower() != 'steam.exe'):
        raise ConfigurationError('Graceful Steam restart requires explicit steam_exe path')
    if 'native_runtime_fixtures' in result and type(result['native_runtime_fixtures']) is not bool:
        raise ConfigurationError('native_runtime_fixtures must be boolean')
    if 'physical_grip_geometry' in result:
        geometry=result['physical_grip_geometry']
        if not isinstance(geometry,dict) or set(geometry)!={'palmPositionGameUnits','palmDirection','nearCastDistanceMetres'}:
            raise ConfigurationError('Physical grip geometry requires explicit palm position/direction and near distance')
        for name,limit in [('palmPositionGameUnits',100),('palmDirection',1)]:
            values=geometry[name]
            if not isinstance(values,list) or len(values)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>limit for v in values):
                raise ConfigurationError('Physical grip geometry vector unavailable')
        if sum(v*v for v in geometry['palmDirection'])<.01:
            raise ConfigurationError('Physical grip palm direction is zero')
        distance=geometry['nearCastDistanceMetres']
        if type(distance) not in (int,float) or not math.isfinite(distance) or not 0<distance<=1:
            raise ConfigurationError('Physical grip near distance outside domain')
    if 'allow_background_physical_vr' in result and type(result['allow_background_physical_vr']) is not bool:
        raise ConfigurationError('allow_background_physical_vr must be boolean')
    if 'allow_owned_save_load' in result and type(result['allow_owned_save_load']) is not bool:
        raise ConfigurationError('allow_owned_save_load must be boolean')
    vr_save_pins = {}
    if 'vr_save_mapping' in result:
        from .vr_save_mapping import staged_pins
        if selected['edition'] != 'vr' or result.get('allow_owned_save_load') is not True:
            raise ConfigurationError('vr_save_mapping requires VR and allow_owned_save_load:true')
        try:
            vr_save_pins = staged_pins(result['vr_save_mapping'])
        except ValueError as error:
            raise ConfigurationError(str(error)) from error
    if 'reuse_test_profile' in result and type(result['reuse_test_profile']) is not bool:
        raise ConfigurationError('reuse_test_profile must be boolean')
    if 'controller_start_positions_metres' in result:
        positions = result['controller_start_positions_metres']
        if not isinstance(positions, dict) or set(positions) != {'left', 'right'}:
            raise ConfigurationError('Controller start positions require both explicit hands')
        for xyz in positions.values():
            if not isinstance(xyz, list) or len(xyz) != 3 or any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 2 for v in xyz):
                raise ConfigurationError('Controller start positions require three finite metre values within [-2,2]')
    for key in PATH_KEYS:
        if result.get(key):
            path = Path(result[key]).expanduser()
            result[key] = str((base / path).resolve())
    mo2 = Path(result["mo2"])
    result.setdefault("mo2_exe", str(mo2 / "ModOrganizer.exe"))
    result.setdefault("mo2_ini", str(mo2 / "ModOrganizer.ini"))
    result.setdefault("fixture_dir", None)
    port = result.setdefault("bridge_port", 8930)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ConfigurationError("bridge_port must be an integer in [1, 65535]")
    mods = result.setdefault("required_mods", ["DevBench"] if selected['edition'] == 'se' else ["DevBench", "VRIK Player Avatar", "HIGGS - Enhanced VR Interaction"])
    if not isinstance(mods, list) or not mods or any(not isinstance(m, str) or not m or m in (".", "..") or "/" in m or "\\" in m for m in mods):
        raise ConfigurationError("required_mods must contain safe mod directory names")
    for key in ("extra_files", "devbench_runtime_files", "collected_files"):
        files = result.setdefault(key, [])
        if not isinstance(files, list) or any(not isinstance(f, str) or not f for f in files):
            raise ConfigurationError(key + " must be a list of file paths")
        result[key] = [str((base / Path(f).expanduser()).resolve()) for f in files]
    if not {p.casefold() for p in result['collected_files']} <= {p.casefold() for p in result['extra_files']}:
        raise ConfigurationError('collected_files must be explicit snapshotted extra_files')
    if len(result['collected_files']) != len({p.casefold() for p in result['collected_files']}):
        raise ConfigurationError('Duplicate collected_files')
    bindings=result.get('subject_state_bindings',{})
    if not isinstance(bindings,dict) or len(bindings)>16:raise ConfigurationError('Bounded subject state bindings object required')
    normalized_bindings={}
    write_fields={'settingsDestination','bodySlotsDestination','bodySlotsSource','handednessProfileIni'}
    destinations=set()
    for subject,binding in bindings.items():
        if not isinstance(subject,str) or not 1<=len(subject)<=96 or any(ord(c)<32 for c in subject):raise ConfigurationError('Stable subject binding name required')
        if (not isinstance(binding,dict) or 'inspectKind' not in binding or set(binding)-{'inspectKind'}-write_fields or
                not isinstance(binding['inspectKind'],str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,96}',binding['inspectKind'])):
            raise ConfigurationError('Subject binding requires exact inspect extension key')
        normalized_bindings[subject]=binding=dict(binding)
        if set(binding)&write_fields:
            if (not write_fields<=set(binding) or not isinstance(binding['handednessProfileIni'],str) or
                    binding['handednessProfileIni'].lower() not in ('skyrimprefs.ini','skyrimvr.ini')):
                raise ConfigurationError('Complete owned subject fixture write binding required')
            for key,suffix in (('settingsDestination','.json'),('bodySlotsDestination','.ini')):
                relative=binding[key]
                if (not isinstance(relative,str) or PureWindowsPath(relative).is_absolute() or PureWindowsPath(relative).drive or
                        not relative.lower().startswith('skse/plugins/') or not relative.lower().endswith(suffix) or
                        any(part in ('','.','..') for part in relative.replace('\\','/').split('/'))):
                    raise ConfigurationError('Fixture destination must be a safe explicit overwrite SKSE/Plugins path')
                target=Path(result['overwrite'])/relative
                if str(target).casefold() in destinations:raise ConfigurationError('Conflicting fixture write destinations')
                destinations.add(str(target).casefold())
                for path in (target,target.with_name(target.name+'.autotest-fixture.tmp')):
                    resolved=str(path.resolve())
                    if resolved.casefold() not in {x.casefold() for x in result['extra_files']}:result['extra_files'].append(resolved)
            source=binding['bodySlotsSource']
            if (not isinstance(source,dict) or set(source)!={'path','sha256'} or not isinstance(source['path'],str) or
                    not isinstance(source['sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',source['sha256'])):
                raise ConfigurationError('Pinned immutable external body-slot baseline required')
            path=(base/Path(source['path'])).resolve()
            if any(path.is_relative_to(Path(result[key])) for key in ('mods','profiles','overwrite','game')):
                raise ConfigurationError('Body-slot baseline must be an immutable external copy')
            binding['bodySlotsSource']={**source,'path':str(path)}
    result['subject_state_bindings']=normalized_bindings
    normalized = []
    for index, plugin in enumerate(plugins):
        destination = plugin['destination']
        target = PureWindowsPath(destination)
        hit_witness = result.get('engine_hit_witness')
        if (hit_witness is not None and target == PureWindowsPath('SKSE/Plugins/devbench.dll')
                and plugin['sha256'] != hit_witness['devbenchSha256']):
            raise ConfigurationError('Staged DevBench DLL SHA-256 conflicts with the engine hit witness pin')
        motion_digest = motion_pins.get(target.name.casefold())
        if target.parent == PureWindowsPath('SKSE/Plugins') and motion_digest and plugin['sha256'] != motion_digest:
            raise ConfigurationError('Staged DLL SHA-256 conflicts with an SE movement hold pin: ' + target.name)
        look_digest = look_pins.get(target.name.casefold())
        if target.parent == PureWindowsPath('SKSE/Plugins') and look_digest and plugin['sha256'] != look_digest:
            raise ConfigurationError('Staged DLL SHA-256 conflicts with an SE gameplay aim pin: ' + target.name)
        mapping_digest = vr_save_pins.get(target.name.casefold())
        if target.parent == PureWindowsPath('SKSE/Plugins') and mapping_digest and plugin['sha256'] != mapping_digest:
            raise ConfigurationError('Staged DLL SHA-256 conflicts with a VR save mapping pin: ' + target.name)
        if target.parent == PureWindowsPath('SKSE/Plugins') and any(
                target.name.casefold() == name.casefold() and plugin['sha256'] != digest
                for dependency in result.get('inspect_dependencies', {}).values()
                for name, digest in dependency['modules'].items()):
            raise ConfigurationError('Staged DLL SHA-256 conflicts with an inspect dependency pin: ' + target.name)
        try:
            source = str((base / Path(plugin['source']).expanduser()).resolve())
        except (OSError, RuntimeError, ValueError) as error:
            raise _field_error(f'staged_plugins[{index}].source', 'invalid-value', 'cannot be resolved') from error
        normalized.append({**plugin, 'source': source, 'destination': destination.replace('\\', '/')})
    result["staged_plugins"] = normalized
    from . import launch_vfs, plugin_order
    try:
        if 'vfs_pins' in result:
            result['vfs_pins'] = launch_vfs.normalize_pins(result['vfs_pins'])
        if 'plugin_order_pins' in result:
            result['plugin_order_pins'] = plugin_order.policy(result['plugin_order_pins'])
        if launch_vfs.required(result):
            launch_vfs.configured_plan(result)
    except ValueError as error:
        raise ConfigurationError(str(error)) from error
    runtime = Path(result["runtime"])
    package = Path(__file__).resolve().parent
    if runtime.is_relative_to(package.parent):
        raise ConfigurationError("Runtime data must be outside the distribution/check-out")
    if any((ancestor / ".git").exists() for ancestor in [runtime, *runtime.parents]):
        raise ConfigurationError("Runtime data must be outside Git check-outs")
    if any(runtime == Path(result[k]) or runtime.is_relative_to(Path(result[k])) for k in ("game", "mods", "profiles", "overwrite", "mo2")):
        raise ConfigurationError("Runtime data must be outside live MO2/game directories")
    P.value = result
    return P.snapshot()

def load(path):
    path = Path(path).resolve()
    return configure(json.loads(path.read_text(encoding="utf-8-sig")), path.parent)

def template(edition='vr'):
    from .editions import target
    selected = target({'game_edition': edition})
    result = {"schemaVersion": 1, "game_edition": edition, "runtime": str(default_runtime() / edition), "mo2": "REPLACE/MO2", "game": "REPLACE/" + selected['bridgeGame'], "mods": "REPLACE/MO2/mods", "profiles": "REPLACE/MO2/profiles", "overwrite": "REPLACE/MO2/overwrite", "bridge_token": "REPLACE/MO2/plugins/mo2aibridge/mo2aibridge-token.txt", "bridge_port": 8930, "skse_logs": "REPLACE/Documents/My Games/" + ('Skyrim VR' if edition == 'vr' else 'Skyrim Special Edition') + "/SKSE", "fixture_dir": "REPLACE/authorized-fixture", "required_mods": ["DevBench"] + (["VRIK Player Avatar", "HIGGS - Enhanced VR Interaction"] if edition == 'vr' else []), "extra_files": [], "staged_plugins": [], "devbench_runtime_files": []}
    if edition == 'vr':
        result['openvr_paths'] = str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "openvr/openvrpaths.vrpath")
    else:
        result['se_shutdown'] = 'window-close-v1'
    return result
