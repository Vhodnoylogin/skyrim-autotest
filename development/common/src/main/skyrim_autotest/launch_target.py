"""Portable MO2 layout, game version and non-secret launch destinations."""

import configparser
import os
from pathlib import Path, PureWindowsPath

from .mo2_profile import _qt


GAME = {'se': 'SkyrimSE.exe', 'vr': 'SkyrimVR.exe'}


def layout(mo2, port=None):
    """Resolve the instance from the same INI for connection and queue checks."""
    ini = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    ini.read_string((mo2 / 'ModOrganizer.ini').read_text(encoding='utf-8-sig'))
    general = ini['General']
    paths = ini['Settings'] if ini.has_section('Settings') else {}
    base = Path(_qt(paths.get('base_directory', str(mo2))).replace('%BASE_DIR%', str(mo2)))
    if not base.is_absolute():
        raise ValueError('Use an absolute MO2 base directory or supply an existing --config')
    value = dict(mo2=str(mo2), game=_qt(general['gamepath']),
                 bridge_token=str(mo2 / 'plugins/mo2aibridge/mo2aibridge-token.txt'))
    for key, option in [('mods', 'mod_directory'), ('profiles', 'profiles_directory'), ('overwrite', 'overwrite_directory')]:
        raw = _qt(paths.get(option, '')).replace('%BASE_DIR%', str(base))
        value[key] = str((base / (raw or key)).resolve())
    value['bridge_port'] = port if port is not None else ini.getint(
        'Plugins', r'MO2%20ApI%20Bridge\port', fallback=8930)
    return value, _qt(general.get('selected_profile', ''))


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


def _absolute(name):
    path = Path(name)
    if not path.is_absolute():
        raise ValueError('A launch target requires an absolute path')
    return str(path.resolve())


def profile_name(name):
    if (not isinstance(name, str) or not name or len(name) > 256 or not name.isprintable()
            or name != name.strip() or name.endswith('.') or PureWindowsPath(name).name != name
            or any(c in '<>:"/\\|?*' for c in name)):
        raise ValueError('Expected a single MO2 profile name')
    return name


def describe(config, edition, profile, mode, *, session, reusable=False):
    """Do not serialize the config, Bridge endpoint, token or paths to credentials."""
    if ((edition == 'se' and mode != 'none') or
            (edition == 'vr' and mode not in ('hardware', 'virtual', 'none'))):
        raise ValueError('VR mode and edition disagree')
    game = Path(_absolute(config['game'])) / GAME[edition]
    return dict(edition=edition, game=str(game), gameVersion=game_version(game),
                mo2=_absolute(config['mo2']), profiles=_absolute(config['profiles']),
                mods=_absolute(config['mods']), profile=profile_name(profile) if profile is not None else None,
                vrMode=mode, session=session, reuseMO2=reusable)


def external(edition, mo2, profile=None, vr_mode=None):
    if mo2 is None:
        if profile is not None or vr_mode is not None:
            raise ValueError('Use --mo2 with --profile or --vr-mode')
        return None
    root = Path(_absolute(mo2))
    try:
        config, _ = layout(root)
    except (configparser.Error, KeyError) as exc:
        raise ValueError('Cannot read the portable MO2 layout') from exc
    mode = vr_mode or ('hardware' if edition == 'vr' else 'none')
    target = describe(config, edition, profile, mode, session='external', reusable=True)
    if (not (root / 'ModOrganizer.exe').is_file() or not target['gameVersion']
            or not all(Path(target[key]).is_dir() for key in ('mods', 'profiles'))):
        raise ValueError('Could not verify MO2, its directories or this game version')
    return target


def managed(config, profile, mode):
    edition = config['game_edition']
    return describe(config, edition, profile, 'virtual' if mode in ('file', 'devkit') else mode,
                    session='managed', reusable=config.get('reuse_test_profile') is True)


def compatible(current, following):
    """Each resource has its own lifetime. Never infer an instance from the requester."""
    same = bool(current and following and current.get('gameVersion')
                and current['edition'] == following['edition']
                and current['gameVersion'] == following['gameVersion']
                and Path(current['game']) == Path(following['game']))
    manager = same and current['reuseMO2'] and following['reuseMO2'] and all(
        Path(current[k]) == Path(following[k]) for k in ('mo2', 'mods', 'profiles'))
    # Managed starts own their SteamVR driver, handles and settings until restoration.
    runtime = (same and current['edition'] == 'vr' and current['session'] == following['session'] == 'external'
               and current['vrMode'] == following['vrMode'] and current['vrMode'] != 'none')
    return dict(mo2=manager, steamVR=runtime)
