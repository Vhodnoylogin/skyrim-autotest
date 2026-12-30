"""Locate a physical MO2 installation and explain an offline connection to an agent."""
from pathlib import Path

from . import profile_inputs
from .launch_target import game_version
from .session_guard import Blocked


def application():
    folder = Path(__file__).resolve().parents[1]
    if folder.name.casefold() == 'skyrimautotest' and folder.parent.name.casefold() == 'skse':
        return folder
    return None


def locate(folder):
    # Portable MO2 uses one directory for the executable, INI and Bridge.
    # Never treat a similarly named mod in another instance as this installation.
    if folder:
        for directory in folder.parents[2:]:
            if (directory / 'ModOrganizer.ini').is_file() and (directory / 'ModOrganizer.exe').is_file():
                return directory
    raise ValueError('No portable MO2 above this mod. Locate its ModOrganizer.ini and pass --mo2, or use --config.')


def active_mods(value, profile):
    source = profile_inputs.source_profile(value, profile)
    return [row[1:] for row in (source/'modlist.txt').read_text(encoding='utf-8-sig').splitlines()
            if row.startswith('+')]


def profiles(value, selected, folder):
    """Prefer the current active profile, then the named product profile or the only match."""
    mod = folder.parents[1]
    if mod.parent != Path(value['mods']).resolve():
        raise ValueError('This installed mod does not belong to the configured MO2 mods directory')
    enabled = []
    for path in sorted(Path(value['profiles']).iterdir(), key=lambda p: p.name.casefold()):
        try:
            if path.is_dir() and mod.name in active_mods(value, path.name):
                enabled.append(path.name)
        except (FileNotFoundError, Blocked):
            continue  # Incomplete or redirected profiles are never candidates.
    standard = 'Skyrim Autotest ' + value['game_edition'].upper()
    preferred = next((n for n in (selected, standard) if n in enabled), None)
    if len(enabled) == 1:
        preferred = enabled[0]
    return dict(selectedProfile=selected, enabledProfiles=enabled, profile=preferred)


def choose(found):
    if not found['enabledProfiles']:
        raise ValueError('Enable this mod in a test profile of the detected MO2 instance')
    if not found['profile']:
        raise ValueError('Multiple enabled profiles. Select the profile for this task with --profile')
    return found['profile']
