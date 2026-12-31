"""SteamVR compatibility of the disposable profile, independent of deployment."""

_DISABLED = frozenset(prefix + ' Unleashed for Skyrim VR' + suffix
                      for prefix in ('OpenComposite', 'Open Composite')
                      for suffix in ('', ' - No Grip Ready Weapon'))
_OCU_NAMES = frozenset(name.casefold() for name in _DISABLED)


def is_opencomposite(name):
    return name.casefold() in _OCU_NAMES


def steamvr_modlist(text):
    """Apply one projection to the legacy deployment plan and the owned SteamVR copy."""
    return '\n'.join('-' + line[1:] if line.startswith('+') and is_opencomposite(line[1:]) else line
                     for line in text.splitlines()) + '\n'
