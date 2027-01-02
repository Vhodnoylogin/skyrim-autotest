"""Prepare one external game configuration from a portable MO2 instance or an existing setup."""
import argparse
import configparser
import json
import os
import re
from pathlib import Path
import tempfile

from . import component_selection, config, editions, installation, profile_inputs
from .command_bus import external_path, initialize
from .launch_target import layout
from .session_guard import Blocked
from .setup import PROVIDER_DESTINATION, prepared_configuration
from .storage import json_bytes, read_json, sha


def describe(edition, folder, mo2=None, profile=None):
    """Report offline discovery separately from launch checks."""
    from . import queue_client
    report = dict(application=str(folder), modFolder=str(folder.parents[1]), edition=edition,
                  launchChecked=False, status='blocked')
    try:
        if component_selection.selected() != (edition,):
            raise ValueError('Missing or incompatible installed edition marker')
        mo2 = mo2.resolve() if mo2 else installation.locate(folder)
        report.update(mo2=str(mo2), launchQueue=queue_client.describe(mo2))
        value, selected = _layout(mo2, edition, None)
        if edition == 'vr':
            from .runner import file_driver_status
            report['vrFileDriver'] = file_driver_status(value['runtime'])
        game = Path(value['game']) / editions.target(value)['executable']
        if not game.is_absolute():
            raise ValueError('MO2 must specify an absolute game path')
        version = installation.game_version(game)
        spec = read_json(folder/'dependencies.json')
        if 'observedGameVersion' in spec:
            if spec.get('edition') != edition:
                raise ValueError('Installed dependencies do not match the selected edition')
            expected = spec['observedGameVersion']
        else:
            expected = next(i['observedVersion'] for i in spec['required'] if i['id'] == 'skyrim-'+edition)
        report.update(gameExecutable=str(game), gameVersion=version, testedVersion=expected,
                      versionMatches=bool(version and version == expected), runtime=value['runtime'],
                      **installation.profiles(value, selected, folder))
        if profile is not None:
            if profile not in report['enabledProfiles']:
                raise ValueError('The requested profile does not enable this mod')
            report['profile'] = profile
        name = installation.choose(report)
        _bind(value, name, folder)
        report['requiredMods'] = value['required_mods']
        report['plugins'] = []
        for item in value.get('test_extensions', []):
            record = read_json(Path(item['path']))
            report['plugins'].append(dict(id=record['id'], version=record['version'], manifest=item['path']))
        if edition == 'se':
            # The observed build is evidence, not a minimum version. A live
            # provider must still admit each requested operation.
            if not isinstance(version, str) or not re.fullmatch(r'1\.(?:[5-9]|[1-9][0-9]+)\.[0-9]+\.[0-9]+', version):
                raise ValueError('Cannot identify a flat Skyrim SE/AE runtime')
            from .se_wait import RUNTIME
            report['unavailableFeatures'] = [] if version == RUNTIME else [
                'se.directPump', 'se.camera', 'se.look', 'se.locomotion',
                'se.photography', 'se.waitGuard', 'world.skee', 'world.obody']
            if not report['versionMatches']:
                report['runtimeWarning'] = 'Untested SE/AE runtime. Verify SKSE, Address Library and DevBench for this executable.'
        elif not report['versionMatches']:
            raise ValueError('Executable does not match the tested VR runtime.')
        report['status'] = 'discovered'
    except (OSError, ValueError, KeyError, StopIteration, TypeError, Blocked, configparser.Error) as error:
        report['reason'] = str(error) or 'Incomplete installation metadata'
    return report


def _documents():
    if os.name != 'nt':
        return Path.home() / 'Documents'
    import ctypes
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, folder) != 0:
        raise ValueError('Cannot locate the current Windows Documents directory')
    return Path(folder.value)


def _layout(mo2, edition, port):
    from . import bridge_environment
    paths, selected = layout(mo2)
    bridge_environment.connection_paths(mo2, paths, port)
    value = config.template(edition)
    if edition == 'se':
        value['se_shutdown'] = 'main-menu-v1'
    else:
        value['vr_shutdown'] = 'console-qqq-grace-v1'
    value.update(paths, fixture_dir=None)
    game_folder = 'Skyrim VR' if edition == 'vr' else 'Skyrim Special Edition'
    value['skse_logs'] = str(_documents() / 'My Games' / game_folder / 'SKSE')
    return value, selected


def discover(mo2, edition, profile, port, *, folder=None):
    """Read one portable instance. Never infer a different game, activate a mod or edit MO2."""
    value, selected = _layout(mo2, edition, port)
    name = profile or (installation.choose(installation.profiles(value, selected, folder)) if folder else selected)
    return _bind(value, name, folder)


def _bind(value, name, folder):
    edition = value['game_edition']
    mo2 = Path(value['mo2'])
    selected = editions.target(value)
    from . import bridge_environment
    bridge = Path(value['bridge_token']).parent
    if bridge == bridge_environment.runtime(mo2) and bridge_environment.installed(mo2):
        value['bridge_environment'] = bridge_environment.SCHEMA
    elif not (bridge / '__init__.py').is_file():
        raise ValueError('Install MO2 API Bridge and enable it before launch')
    mods = Path(value['mods'])
    active = installation.active_mods(value, name)
    from .installed_plugins import discover
    # Offline discovery selects the installed client and its optional test exports.
    # Only the live Bridge can name the active DevBench provider (including Overwrite).
    managed = bool(value.get('bridge_environment'))
    value['required_mods'] = discover(value, active, require_devbench=not managed, application=folder)
    game = Path(value['game'])
    if not game.is_absolute():
        raise ValueError('MO2 must specify an absolute game path')
    if not value.get('bridge_environment') and (mo2 / 'plugins/rootbuilder').is_dir():
        if edition == 'se':
            from . import root_builder_passive
            value['root_builder_passive'] = root_builder_passive.discover(mo2, game)
            value['extra_files'].append(str(game / 'd3dx9_42.log'))
        else:
            from . import root_builder
            policy = root_builder.discover(mo2, game, mods, active)
            if policy:
                value['root_builder'] = policy
                value['root_builder_data'] = str(root_builder.cache_path(mo2, game))
    if not value.get('bridge_environment'):
        profile_inputs.launch_files(dict(value, mo2_exe=str(mo2 / 'ModOrganizer.exe'),
                                    mo2_ini=str(mo2 / 'ModOrganizer.ini')), name, selected)
    if edition == 'vr':
        from .vr_startup import prepare_process_custody
        value['vr_process_custody'] = prepare_process_custody(value['openvr_paths'])
    if managed:
        return value, name, None
    # modlist is in winner-first order. A deployed override takes precedence over mods.
    layers = [Path(value['overwrite']), *(mods / mod for mod in active),
              Path(value['game']) / 'Data']
    candidate = next((root / PROVIDER_DESTINATION for root in layers if (root / PROVIDER_DESTINATION).is_file()), None)
    original = read_json(candidate) if candidate else {}
    if not isinstance(original, dict):
        raise ValueError('DevBench configuration must be a JSON object')
    return value, name, json_bytes(dict(original, alwaysActive=True))


def prepare_session(value, directory, options):
    if options.mode == 'script':
        return
    # A finite scenario's native mutation grants do not carry into a live agent session.
    value.pop('native_session', None)
    if options.mode == 'assist':
        agent = dict(binding=dict(provider=options.provider or 'local', agentId=options.agent,
                                  conversationId=options.conversation),
                     textSourceId='player.text', voiceSourceId='player.voice')
        hold = dict(channelConfig=str(directory / 'channel.json'), sourceId='operator.actions',
                    maximumSeconds=options.seconds, allowedTools=['inspect'], agentInput=agent)
        if options.se_move_hold or options.vr_move_policy:
            hold['allowedTools'].append('platform')
            if options.se_move_hold:
                hold['seMoveHold'] = True
            else:
                if 'vr_hardware' in value:
                    raise ValueError('VR move holds require a virtual VR test driver')
                hold['vrMoveHold'] = read_json(external_path(options.vr_move_policy, 'VR movement policy'))
        value['interactive_session'] = hold
        return
    allowed = ['inspect', 'menu', 'platform', 'input', 'papyrus']
    if value.get('video_capture'):
        from .video import TOOLS as video_tools
        allowed.extend(sorted(video_tools))
    if value['game_edition'] == 'vr' and 'vr_hardware' not in value:
        allowed.append('driver')
    value['interactive_session'] = dict(channelConfig=str(directory / 'channel.json'), sourceId='operator.actions',
                                        maximumSeconds=options.seconds, allowedTools=allowed)


def main(argv, configuration=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest connect', description=__doc__)
    parser.add_argument('--mo2', type=Path, help='Portable MO2 folder (default: detect from installed mod)')
    parser.add_argument('--profile')
    parser.add_argument('--bridge-port', type=int)
    parser.add_argument('--hardware-driver', help='Pin an installed SteamVR driver by name, e.g. lighthouse')
    parser.add_argument('--directory', type=Path, help='Fresh external configuration folder')
    parser.add_argument('--runtime', type=Path, help='External runs and dependency directory for this edition')
    parser.add_argument('--calibration', type=Path, help='Existing calibrated virtual SkyrimPrefs.ini for a new VR test profile')
    parser.add_argument('--edition', choices=component_selection.EDITIONS)
    parser.add_argument('--mode', choices=component_selection.MODES, default='script',
                        help='Run a script, connect an agent or pair a player with an agent')
    parser.add_argument('--provider', help='Assist agent provider (default: local)')
    parser.add_argument('--agent', help='Exact agent ID for assist')
    parser.add_argument('--conversation', help='Exact conversation ID for assist')
    movement = parser.add_mutually_exclusive_group()
    movement.add_argument('--se-move-hold', action='store_true', help='Enable preconfigured SE motion for assist')
    movement.add_argument('--vr-move-policy', type=Path, help='Explicit pinned virtual VR motion policy for assist')
    parser.add_argument('--seconds', type=int, default=900)
    args, rest = parser.parse_known_args(argv)
    if args.mode == 'assist':
        from .command_bus import binding_value
        if not args.agent or not args.conversation:
            raise ValueError('Player assistance needs --agent and --conversation')
        binding_value(dict(provider=args.provider or 'local', agentId=args.agent, conversationId=args.conversation))
    elif any((args.agent, args.provider, args.conversation, args.se_move_hold, args.vr_move_policy)):
        raise ValueError('Only assist accepts player binding and movement options')
    if rest:
        parser.error('unrecognized arguments: ' + ' '.join(rest))
    try:
        if configuration:
            if args.mo2 or args.bridge_port is not None:
                parser.error('Use either existing --config or MO2 discovery')
            value = config.load(configuration)
            edition = value['game_edition']
            if args.edition and args.edition != edition:
                raise ValueError('The supplied configuration belongs to a different edition')
            if value.get('interactive_session'):
                raise ValueError('Choose the base configuration without an active channel')
            profile, prepared = args.profile, None
        else:
            edition = args.edition or component_selection.default_edition()
            component_selection.require(edition)
            folder = installation.application()
            mo2 = args.mo2 or installation.locate(folder)
            value, profile, prepared = discover(mo2.resolve(), edition, args.profile, args.bridge_port, folder=folder)
        if args.hardware_driver:
            if edition != 'vr' or configuration:
                raise ValueError('Select --hardware-driver only when discovering a VR installation')
            from .vr_hardware import installed_policy
            value['vr_hardware'] = installed_policy(value, args.hardware_driver)
        if args.runtime:
            value['runtime'] = str(external_path(args.runtime, 'runtime directory'))
        if args.calibration:
            if configuration or edition != 'vr' or 'vr_hardware' in value:
                raise ValueError('Use --calibration during virtual VR discovery only')
            donor = external_path(args.calibration, 'virtual player preferences')
            value['vr_virtual_calibration'] = dict(source=str(donor), sha256=sha(donor))
        if edition == 'vr' and 'vr_hardware' not in value:
            value.setdefault('allow_background_physical_vr', True)
        default = config.default_runtime() / 'settings' / edition / args.mode
        dest = external_path((args.directory or default).absolute(), 'settings directory')
        if dest.exists():
            raise ValueError(f'Existing settings preserved at {dest}. Use --directory for a new configuration.')
        if any(dest.is_relative_to(Path(value[k]).resolve()) for k in ('game', 'mo2', 'mods', 'profiles', 'overwrite')):
            raise ValueError('Choose an external settings directory')
        if prepared:
            value = prepared_configuration(value, dest, prepared)
        prepare_session(value, dest, args)
        config.configure(value)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / 'settings'
            stage.mkdir()
            if prepared:
                (stage / 'prepared-devbench-config.json').write_bytes(prepared)
            (stage / 'config.json').write_bytes(json_bytes(value))
            if args.mode != 'script':
                channel = stage / 'channel.json'
                initialize(channel)
                # Build token and database privately before committing the directory.
                data = read_json(channel)
                for key in ('tokenFile', 'database'):
                    data[key] = str(dest / Path(data[key]).name)
                channel.write_bytes(json_bytes(data))
            stage.rename(dest)
        print(json.dumps(dict(edition=edition, mode=args.mode, profile=profile, configuration=str(dest / 'config.json'),
                              bridgePort=value['bridge_port'], runtime=value['runtime'], launchChecked=False)))
        return 0
    except (KeyError, Blocked, configparser.Error) as error:
        raise ValueError(f'Cannot configure this installation: {error}') from error
