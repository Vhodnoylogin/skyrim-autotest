"""Optional Skyrim in-game calibration preferences for a disposable virtual VR player."""
import hashlib
import re
from pathlib import Path


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _values(text):
    values = {}
    active = found = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('['):
            active = line.casefold() == '[vr]'
            if active and found:
                raise ValueError('Ambiguous VR preferences section')
            found |= active
        elif active:
            key, _, value = line.partition('=')
            key = key.strip().casefold()
            if key in ('bonetimecalibrationcompleted', 'fcharacterheightoffset'):
                if key in values:
                    raise ValueError('Duplicate VR calibration preference')
                values[key] = value.strip()
    return values


def read(configuration):
    spec = configuration['vr_virtual_calibration']
    if (configuration.get('game_edition') != 'vr' or 'vr_hardware' in configuration
            or configuration.get('reuse_test_profile') or type(spec) is not dict
            or set(spec) != {'source', 'sha256'} or type(spec['source']) is not str
            or not Path(spec['source']).is_absolute()):
        raise ValueError('VR calibration requires a pinned absolute source and disposable virtual profile')
    path = Path(spec['source'])
    if not path.is_file() or path.stat().st_size > 1048576:
        raise ValueError('Missing or oversized VR calibration source')
    data = path.read_bytes()
    if _digest(data) != spec['sha256']:
        raise ValueError('VR calibration source changed')
    values = _values(data.decode('utf-8-sig'))
    height = values.get('fcharacterheightoffset', '')
    if (values.get('bonetimecalibrationcompleted') != '1'
            or not re.fullmatch(r'[+-]?[0-9]{1,3}(?:\.[0-9]{1,8})?', height)):
        raise ValueError('Source lacks completed in-game calibration and numeric character height offset')
    return height


def apply(session, configuration, source, profile):
    from .runner import set_ini
    state = session.state
    if (state.get('borrowedMO2') or state.get('driverBackend') != 'file'
            or state.get('inputBackend') != 'driver' or profile.resolve() == source.resolve()
            or profile != Path(configuration['profiles']) / ('Autotest-' + state['id'])
            or profile.resolve() != profile or str(profile) != state['testProfile']):
        raise ValueError('Calibration only applies to the owned disposable virtual profile')
    height = read(configuration)
    target = profile / 'SkyrimPrefs.ini'
    if target.is_symlink() or target.resolve() != target or (target.exists() and target.stat().st_nlink != 1):
        raise ValueError('Unsafe VR preferences destination')
    data = target.read_bytes() if target.exists() else b''
    text = data.decode('utf-8-sig')
    if _values(text):
        raise ValueError('Explicit VR calibration cannot replace existing calibration preferences')
    text = re.sub(r'(?im)^[ \t]*\[vr\][ \t]*(?=\r?$)', '[VR]', text)
    text = set_ini(text.rstrip() + '\n', 'VR', 'fCharacterHeightOffset', height)
    text = set_ini(text, 'VR', 'bOneTimeCalibrationCompleted', '1')
    if _values(text) != {'bonetimecalibrationcompleted': '1', 'fcharacterheightoffset': height}:
        raise ValueError('Ambiguous prepared VR calibration')
    target.write_bytes(text.encode('utf-8'))
    receipt = dict(sourceSha256=configuration['vr_virtual_calibration']['sha256'],
                   beforeSha256=_digest(data), preparedSha256=_digest(target.read_bytes()),
                   heightOffset=height, scope='disposable-virtual-player-only')
    state['virtualCalibration'] = receipt
    session.save()
    session.log('virtual-calibration-prepared', **receipt)
