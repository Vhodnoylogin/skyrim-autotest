"""Admission for standalone component installations and legacy full portables."""
import json
from pathlib import Path
import re
import stat


FILENAME = 'component-selection.json'
EDITIONS = ('se', 'vr')
# Developer builds contain both implementations. Public packages ship only the selected one.
HAS_SE = Path(__file__).with_name('se_gameplay.py').is_file()
HAS_VR = Path(__file__).with_name('vr_controller.py').is_file()
MODES = ('script', 'agent')
OPTIONAL = (*EDITIONS, 'semi-test')
SCHEMA = 'skyrim-autotest-component-selection/1'
_SHA = re.compile(r'[0-9a-f]{64}\Z')


def roles(value):
    if (type(value) not in (tuple, list) or not all(type(item) is str and item in OPTIONAL for item in value)
            or len(value) != len(set(value)) or not set(value).intersection(EDITIONS)):
        raise ValueError('Select SE or VR (or both) before adding the semi-test component')
    return tuple(item for item in OPTIONAL if item in value)


def selected():
    marker = Path(__file__).resolve().parent.parent / FILENAME
    try:
        entry = marker.lstat()
    except FileNotFoundError:
        # Full portable and wheel retain their existing all-capabilities contract.
        return None
    if (not stat.S_ISREG(entry.st_mode) or getattr(entry, 'st_file_attributes', 0) & 0x400
            or not 0 < entry.st_size <= 4096):
        raise ValueError('Invalid installed component selection')
    with marker.open('rb') as stream:
        value = json.loads(stream.read(4097))
    if (type(value) is not dict or set(value) != {'contract', 'roles', 'componentManifestSha256'}
            or value['contract'] != SCHEMA or type(value['componentManifestSha256']) is not str
            or not _SHA.fullmatch(value['componentManifestSha256'])):
        raise ValueError('Invalid installed component selection')
    return roles(value['roles'])


def require(*required):
    components = selected()
    for edition, present in (('se', HAS_SE), ('vr', HAS_VR)):
        if edition in required and not present:
            raise ValueError('Missing installed Skyrim Autotest component: ' + edition)
    if components is not None:
        missing = sorted(set(required) - set(components))
        if missing:
            raise ValueError('Missing installed Skyrim Autotest component: ' + ', '.join(missing))


def default_edition():
    components = selected()
    return 'se' if not HAS_VR or components is not None and 'vr' not in components else 'vr'


def deferred_assist(*, help_only=False):
    """Keep both public entry points inert until player assistance is available."""
    print(json.dumps({'result': 'deferred', 'mode': 'assist', 'availableModes': MODES,
                      'reason': 'Polygon chat and voice are deferred. Choose script or agent.'}))
    return 0 if help_only else 2
