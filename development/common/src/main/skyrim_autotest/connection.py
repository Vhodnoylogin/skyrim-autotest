"""Prepare one external game configuration from a portable MO2 instance or an existing setup."""
import argparse
import configparser
import json
from pathlib import Path
import tempfile

from . import component_selection, config, editions, profile_inputs
from .command_bus import external_path, initialize
from .session_guard import Blocked
from .setup import PROVIDER_DESTINATION, prepared_configuration
from .storage import json_bytes, read_json, sha


def _qt(text):
    if text.startswith('@ByteArray(') and text.endswith(')'):
        text = text[11:-1]
    return text.replace('\\\\', '\\')


def _documents():
    import os
    if os.name != 'nt':
        return Path.home() / 'Documents'
    import ctypes
    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, folder) != 0:
        raise ValueError('Cannot locate the current Windows Documents directory')
    return Path(folder.value)


def discover(mo2, edition, profile, port):
    """Read one portable instance. Never infer a different game, activate a mod or edit MO2."""
    ini = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    ini.read_string((mo2 / 'ModOrganizer.ini').read_text(encoding='utf-8-sig'))
    general = ini['General']
    paths = ini['Settings'] if ini.has_section('Settings') else {}
    base = Path(_qt(paths.get('base_directory', str(mo2))).replace('%BASE_DIR%', str(mo2)))
    if not base.is_absolute():
        raise ValueError('Use an absolute MO2 base directory or supply an existing --config')
    value = config.template(edition)
    if edition == 'se':
        value['se_shutdown'] = 'main-menu-v1'
    else:
        value['vr_shutdown'] = 'console-qqq-grace-v1'
    value.update(mo2=str(mo2), game=_qt(general['gamepath']), fixture_dir=None,
                 bridge_token=str(mo2 / 'plugins/mo2aibridge/mo2aibridge-token.txt'))
    game_folder = 'Skyrim VR' if edition == 'vr' else 'Skyrim Special Edition'
    value['skse_logs'] = str(_documents() / 'My Games' / game_folder / 'SKSE')
    for key, option in [('mods', 'mod_directory'), ('profiles', 'profiles_directory'), ('overwrite', 'overwrite_directory')]:
        raw = _qt(paths.get(option, '')).replace('%BASE_DIR%', str(base))
        value[key] = str((base / (raw or key)).resolve())
    value['bridge_port'] = port if port is not None else ini.getint(
        'Plugins', r'MO2%20ApI%20Bridge\port', fallback=8930)
    name = profile or _qt(general.get('selected_profile', ''))
    selected = editions.target(value)
    source = profile_inputs.source_profile(value, name)
    if not (Path(value['bridge_token']).parent / '__init__.py').is_file():
        raise ValueError('Install MO2 API Bridge and enable it before launch')
    mods = Path(value['mods'])
    active = [line[1:] for line in (source / 'modlist.txt').read_text(encoding='utf-8-sig').splitlines()
              if line.startswith('+')]
    plugins = {mod: profile_inputs.plugin_directory(mods, mod) for mod in active}
    providers = [mod for mod in active if (plugins[mod] / 'devbench.dll').is_file()]
    if len(providers) != 1:
        raise ValueError('Enable exactly one DevBench mod in the test profile, or supply a pinned --config')
    value['required_mods'] = providers
    game = Path(value['game'])
    if not game.is_absolute():
        raise ValueError('MO2 must specify an absolute game path')
    if (mo2 / 'plugins/rootbuilder').is_dir():
        if edition == 'se':
            from . import root_builder_passive
            value['root_builder_passive'] = root_builder_passive.discover(mo2, game)
            value['extra_files'].append(str(game / 'd3dx9_42.log'))
        elif not (game / selected['loader']).exists():
            from . import root_builder
            value['root_builder'] = root_builder.discover(mo2, game, mods, active)
            value['root_builder_data'] = str(root_builder.cache_path(mo2, game))
    profile_inputs.launch_files(dict(value, mo2_exe=str(mo2 / 'ModOrganizer.exe'),
                                mo2_ini=str(mo2 / 'ModOrganizer.ini')), name, selected)
    if edition == 'vr':
        from .vr_startup import prepare_process_custody
        value['vr_process_custody'] = prepare_process_custody(value['openvr_paths'])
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
    settings = dict(channelConfig=str(directory / 'channel.json'), sourceId='operator.actions',
                    maximumSeconds=options.seconds, allowedTools=['inspect', 'menu', 'platform'])
    if options.mode == 'agent':
        settings['allowedTools'].extend(['input', 'papyrus'])
        if value['game_edition'] == 'vr' and 'vr_hardware' not in value:
            settings['allowedTools'].append('driver')
    else:
        if not options.conversation or not options.agent:
            raise ValueError('Assisted sessions require --conversation and --agent for the actual player chat')
        binding = dict(provider=options.provider, conversationId=options.conversation, agentId=options.agent)
        settings.update(agentInput=dict(binding=binding, textSourceId='player.text', voiceSourceId='player.voice'),
                        manageCommandEndpoint=True, ownerScene={}, timeoutPolicy='preserve-manual')
        if options.allow_move:
            settings['ownerScene']['returnHotkey'] = 'ctrl-shift-f10'
            if value['game_edition'] == 'se':
                settings['seMoveHold'] = True
            else:
                pins = {Path(row['destination']).name.lower(): row['sha256'] for row in value['staged_plugins']}
                settings['vrMoveHold'] = dict(role=options.hand, devbenchSha256=pins['devbench.dll'],
                                              observerSha256=pins['skyrimworldobserver.dll'])
    value['interactive_session'] = settings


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
    parser.add_argument('--mode', choices=('script', 'agent', 'assist'), default='script')
    parser.add_argument('--seconds', type=int, default=900)
    parser.add_argument('--provider', default='local')
    parser.add_argument('--conversation')
    parser.add_argument('--agent')
    parser.add_argument('--allow-move', action='store_true', help='Enable witnessed movement on a prepared assisted stand')
    parser.add_argument('--hand', choices=('left', 'right'), default='left')
    args = parser.parse_args(argv)
    if args.mode != 'assist' and (args.allow_move or args.agent or args.conversation):
        parser.error('Player chat settings are only for --mode assist')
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
            mo2 = args.mo2 or next((d for d in Path(__file__).resolve().parents if (d / 'ModOrganizer.ini').is_file()), None)
            if not mo2:
                raise ValueError('Supply --mo2 with the absolute portable MO2 folder')
            value, profile, prepared = discover(mo2.resolve(), edition, args.profile, args.bridge_port)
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
