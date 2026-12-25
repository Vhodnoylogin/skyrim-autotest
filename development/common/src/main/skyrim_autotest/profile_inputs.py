"""MO2 source-profile checks and verified order-document copies."""

from hashlib import sha256
from pathlib import Path, PureWindowsPath
import os
import shutil
import stat

from .session_guard import Blocked
from .editions import validate_mo2_loader


def source_profile(configuration, profile):
    if (not isinstance(profile, str) or not profile or profile in ('.', '..')
            or PureWindowsPath(profile).name != profile or profile[-1] in '. '
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in profile)):
        raise Blocked('Invalid profile name', admission_code='invalid_profile')
    profiles = Path(configuration['profiles'])
    source = profiles / profile
    if source.resolve() != profiles.resolve() / profile:
        raise Blocked('Source profile is redirected within or outside the configured profiles directory',
                      admission_code='invalid_profile')
    return source


def launch_files(configuration, profile, selected):
    source = source_profile(configuration, profile)
    game = Path(configuration['game'])
    ini = Path(configuration['mo2_ini'])
    required = {'missing_mo2': Path(configuration['mo2_exe']), 'missing_mo2_ini': ini,
                'missing_game': game / selected['executable'], 'missing_modlist': source / 'modlist.txt'}
    if not configuration.get('root_builder'):
        required['missing_loader'] = game / selected['loader']
    for code, path in required.items():
        if not path.is_file():
            raise Blocked(f'Missing required file: {path}', admission_code=code)
    try:
        loader = (validate_mo2_loader(ini.read_text(encoding='utf-8-sig'), configuration)
                  if selected['edition'] == 'se' or configuration.get('vr_process_custody') else None)
    except ValueError as error:
        raise Blocked(str(error), admission_code='loader_contract') from error
    return source, loader


def selected_mods(configuration, modlist):
    enabled = {line[1:] for line in modlist.decode('utf-8-sig').splitlines() if line.startswith('+')}
    required = set(configuration['required_mods'])
    if not required <= enabled:
        raise Blocked('Required disabled mods: ' + str(sorted(required - enabled)), admission_code='missing_required_mods')
    composition = configuration.get('copied_profile_mods')
    effective = set(composition['enabledMods']) if composition is not None else enabled
    if not effective <= enabled:
        raise Blocked('Copied-profile composition cannot enable source-disabled/missing mods: ' + str(sorted(effective - enabled)))
    if not required <= effective:
        raise Blocked('Copied-profile composition excludes required mods: ' + str(sorted(required - effective)))
    return enabled, required, effective


def installed_dlls(mods_directory, required, *, fingerprint):
    return {str(file.relative_to(mods_directory)): fingerprint(file)
            for _, _, plugins in plugin_directories(Path(mods_directory), sorted(required))
            for file in plugins.glob('*.dll')}


def plugin_directories(mods_directory, mods):
    """Validate each enabled folder once per scan, preserving its MO2 spelling."""
    parent = mods_directory.resolve()
    for mod in mods:
        if not mod or PureWindowsPath(mod).name != mod or mod in ('.', '..'):
            raise Blocked('Enabled mod path escapes the configured mods directory')
        root = mods_directory / mod
        base = root.resolve()
        if base == parent or not base.is_relative_to(parent):
            raise Blocked('Enabled mod path escapes the configured mods directory')
        # Most mods have no SKSE folder. A broken link still needs validation.
        try:
            (root / 'SKSE').lstat()
        except FileNotFoundError:
            continue
        plugins = root / 'SKSE/Plugins'
        if not plugins.resolve().is_relative_to(base):
            raise Blocked('SKSE plugin directory escapes its mod directory: ' + mod)
        yield mod, base, plugins


def root_builder_files(configuration, source, edition, *, require_idle=True):
    """Use the same Root Builder verifier for offline and live preflight."""
    root_contract = passive_contract = original = data = None
    mo2 = Path(configuration['mo2'])
    if configuration.get('root_builder'):
        from . import root_builder
        try:
            root_contract = root_builder.preflight(configuration, source)
        except (ValueError, OSError, KeyError) as error:
            raise Blocked('Root Builder preflight: ' + str(error), admission_code='root_builder') from error
        data = Path(root_contract['paths']['root_builder_data'])
        original = data / 'Backup/openvr_api.dll'
        if not original.is_file() or original.stat().st_size >= 2000000:
            raise Blocked('Explicit Root Builder needs its pinned game/version stock OpenVR backup')
    elif edition == 'vr' and 'vr_hardware' not in configuration:
        originals = [path for path in (mo2 / 'plugins/data/RootBuilder').rglob('openvr_api.dll')
                     if path.parent.name == 'Backup' and path.stat().st_size < 2000000]
        if len(originals) != 1:
            raise Blocked('Need exactly one verified stock openvr_api.dll in Root Builder backup')
        original = originals[0]
        data = original.parent.parent
    elif edition == 'se' and (
            configuration.get('root_builder_passive') or (mo2 / 'plugins/data/RootBuilder').exists()
            or (mo2 / 'plugins/rootbuilder').exists()
            or any((mod / 'Root').is_dir() for mod in Path(configuration['mods']).iterdir())):
        if not configuration.get('root_builder_passive'):
            raise Blocked('SE Root Builder integration is not qualified; no Root Builder files will be modified')
        from . import root_builder_passive
        try:
            passive_contract = root_builder_passive.preflight(configuration, source, require_idle=require_idle)
        except (ValueError, OSError, KeyError) as error:
            raise Blocked('Passive Root Builder preflight: ' + str(error), admission_code='root_builder') from error
    return root_contract, passive_contract, original, data


def order_documents(source, *, require_all=False):
    """Read raw MO2 order bytes within the confirmed physical profile."""
    from .copied_profile import FILES
    from .devbench_startup import _metadata

    limit = 4 * 1024 * 1024
    result = {}

    for name in FILES:
        path = source / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            if name == 'modlist.txt' or require_all:
                raise ValueError('Source profile is missing ' + name) from None
            continue
        if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or info.st_size > limit):
            raise ValueError('MO2 order document is not a bounded regular file: ' + name)
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
            if (len(raw) != info.st_size or _metadata(os.fstat(stream.fileno())) != _metadata(info)
                    or _metadata(path.lstat()) != _metadata(info)):
                raise ValueError('MO2 order document changed while reading: ' + name)
        result[name] = raw
    return result


def pinned_order_documents(profile, expected):
    """Return exactly the verified order bytes, including absence of optional order files."""
    info = profile.lstat()
    if (not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
            or profile.resolve() != profile.parent.resolve() / profile.name):
        raise ValueError('MO2 profile directory is linked or redirected')
    if type(expected) is not dict or 'modlist.txt' not in expected:
        raise ValueError('Preflight source profile order pins are missing')
    documents = order_documents(profile)
    observed = {name: sha256(raw).hexdigest() for name, raw in documents.items()}
    changed = (expected.keys() ^ observed.keys()) | {
        name for name in expected.keys() & observed.keys() if expected[name] != observed[name]}
    if changed:
        raise ValueError('MO2 profile order differs from preflight: ' + ', '.join(sorted(changed)))
    return documents


def copy_profile_files(source, target, *, order_snapshot=None):
    """Copy top-level settings, using captured bytes when order documents are pinned."""
    from .copied_profile import FILES

    pinned_names = set(FILES) if order_snapshot is not None else set()
    for path in source.iterdir():
        if path.name.casefold() not in pinned_names and path.is_file():
            shutil.copy2(path, target / path.name)
    for name, raw in (order_snapshot or {}).items():
        with (target / name).open('xb') as stream:
            stream.write(raw)


def qualification_locations(configuration, effective_mods):
    """Prove physical mod directories and the original selection for save custody."""
    from .save_protection import selected_profile

    mods = Path(configuration['mods']).resolve()
    for name in sorted(effective_mods):
        path = (mods / name).resolve()
        if path.parent != mods or not path.is_dir():
            raise ValueError('Enabled profile mod has no exact installed directory: ' + name)
    original = selected_profile(configuration['mo2_ini'])
    profiles = Path(configuration['profiles']).resolve()
    active = profiles / original
    if active.resolve() != active or not active.is_dir():
        raise ValueError('MO2 original selected profile is unavailable for save custody')
    return original
