"""Locate a physical MO2 installation and explain an offline connection to an agent."""
import os
from pathlib import Path

from . import profile_inputs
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


def game_version(path):
    """Read the version Windows shows without starting or importing the game."""
    if os.name != 'nt' or not path.is_file():
        return None
    import ctypes as c
    api = c.WinDLL('version')
    name = c.c_wchar_p(str(path))
    size = api.GetFileVersionInfoSizeW(name, None)
    if not 0 < size <= 1024*1024:
        return None
    data = c.create_string_buffer(size)
    words, count = c.POINTER(c.c_uint32)(), c.c_uint()
    if (not api.GetFileVersionInfoW(name, 0, size, data) or
            not api.VerQueryValueW(data, c.c_wchar_p('\\'), c.byref(words), c.byref(count)) or
            count.value < 16 or not words or words[0] != 0xFEEF04BD):
        return None
    # SkyrimVR.exe 1.4.15.0 has 1.0.0.0 in VS_FIXEDFILEINFO. Use its localized FileVersion.
    translations = c.POINTER(c.c_uint16)()
    if api.VerQueryValueW(data, r'\VarFileInfo\Translation', c.byref(translations), c.byref(count)):
        versions = set()
        for offset in range(0, count.value // 4 * 2, 2):
            lang, code = translations[offset:offset + 2]
            key = f'\\StringFileInfo\\{lang:04x}{code:04x}\\FileVersion'
            value, length = c.c_void_p(), c.c_uint()
            if api.VerQueryValueW(data, key, c.byref(value), c.byref(length)) and 1 < length.value <= 64:
                versions.add(c.wstring_at(value, length.value).rstrip('\0').strip())
        if versions:
            return versions.pop() if len(versions) == 1 else None
    return '.'.join(str(n) for n in (words[2] >> 16, words[2] & 65535, words[3] >> 16, words[3] & 65535))
