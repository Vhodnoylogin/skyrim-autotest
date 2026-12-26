"""Record the mapped DLLs and backing-file identities in an owned game."""

import copy
import hashlib
import json
import ntpath
import re
import stat
import time
from pathlib import Path

from .storage import atomic_json
from . import mapped_images
from .component_selection import HAS_SE, HAS_VR
from .platform_client import PlatformClient, owned_world


_FILE = 'qualification-modules.json'
_LIMIT = 65536
_MAX_IMAGE_SIZE = 512 * 1024 * 1024
_LEGACY_BASIS = 'unique loaded module path and stable disk image'
QUALIFICATION_MAPPED_IMAGE_EVIDENCE = 2
_SHA256 = re.compile(r'[0-9a-f]{64}')
_COMMON = ('devbench.dll', 'skyrimworldobserver.dll', 'autotestexampleobserver.dll')
_VR_INSTALLED = ('vrik.dll', 'higgs_vr.dll')
_MODULES, _POLICIES = {}, {}
if HAS_SE:
    from . import engine_hit_witness, se_look, se_motion
    _MODULES['se'] = _COMMON + (se_look.MODULE.casefold(), se_motion.DLL.casefold())
    _POLICIES['se'] = {'se_look': se_look.staged_pins, 'se_motion': se_motion.staged_pins}
if HAS_VR:
    from . import vr_save_mapping
    _MODULES['vr'] = _COMMON + (vr_save_mapping.MODULE.casefold(),) + _VR_INSTALLED
    _POLICIES['vr'] = {'vr_save_mapping': vr_save_mapping.staged_pins}


def _pins(state, edition, *, resolve_installed=True):
    configuration = state.get('configuration', {})
    if edition not in _MODULES or configuration.get('game_edition', 'vr') != edition:
        raise ValueError('Qualification module evidence has the wrong edition')
    names, pins, staged = _MODULES[edition], {}, set()
    if edition == 'vr' and configuration.get('vr_save_mapping', {}).get('mode') == vr_save_mapping.FILES:
        names = _COMMON + _VR_INSTALLED

    def add(name, digest):
        name = ntpath.basename(name).casefold()
        if name not in names:
            return
        if type(digest) is not str or not _SHA256.fullmatch(digest):
            raise ValueError('Invalid qualification module SHA-256 pin: ' + name)
        if name in pins and pins[name] != digest:
            raise ValueError('Conflicting qualification module SHA-256 pins: ' + name)
        pins[name] = digest

    for record in configuration.get('staged_plugins', ()):
        folder, filename = ntpath.split(ntpath.normpath(record['destination']))
        name = filename.casefold()
        if folder.casefold() != r'skse\plugins' or name not in names:
            continue
        if name in staged:
            raise ValueError('Ambiguous staged qualification module target: ' + name)
        staged.add(name)
        add(name, record['sha256'])

    for key, resolver in _POLICIES[edition].items():
        if key in configuration:
            for name, digest in resolver(configuration[key]).items():
                add(name, digest)
    if edition == 'se' and 'engine_hit_witness' in configuration:
        add('devbench.dll', engine_hit_witness.policy(configuration['engine_hit_witness'])['devbenchSha256'])
    for dependency in configuration.get('inspect_dependencies', {}).values():
        for name, digest in dependency['modules'].items():
            add(name, digest)
    for record in state.get('testExtensionPlan', {}).values():
        provider = record['export'].get('providerModule')
        if provider:
            add(provider['basename'], provider['sha256'])

    if edition == 'vr' and resolve_installed:
        installed = state.get('preflight', {}).get('dlls', {})
        for name in _VR_INSTALLED:
            if name in staged:
                continue  # A staged override is the intended effective image.
            candidates = [digest for path, digest in installed.items() if ntpath.basename(path).casefold() == name]
            if len(candidates) != 1:
                raise ValueError('Qualification requires one installed preflight DLL pin for ' + name)
            add(name, candidates[0])

    deferred = _VR_INSTALLED if edition == 'vr' and not resolve_installed else ()
    missing = [name for name in names if name not in pins and name not in deferred]
    if missing:
        raise ValueError('Missing qualification module SHA-256 pins: ' + ', '.join(missing))
    return {name: pins[name] for name in names if name in pins}


def declared_pins(configuration, edition, extension_plan):
    """Check matching provider declarations before any game can be started."""
    return _pins({'configuration': configuration, 'testExtensionPlan': extension_plan}, edition,
                 resolve_installed=False)


def preflight_pins(configuration, edition, extension_plan, preflight):
    """Also require physical VR fixture pins from the selected profile inventory."""
    return _pins({'configuration': configuration, 'testExtensionPlan': extension_plan,
                  'preflight': preflight}, edition)


def _valid_game(game):
    return (type(game) is dict and set(game) == {'pid', 'birth', 'path'}
            and all(type(game[key]) is int and game[key] > 0 for key in ('pid', 'birth'))
            and type(game['path']) is str and ntpath.isabs(game['path']))


def _binding(state, edition):
    game, run_id = state.get('game'), state.get('id')
    if not _valid_game(game) or type(run_id) is not str or not run_id:
        raise ValueError('Qualification module evidence requires a run and full game process identity')
    return {'runId': run_id, 'edition': edition, 'game': copy.deepcopy(game)}


def _matches_binding(value, binding):
    return _valid_game(value.get('game')) and all(value.get(key) == field for key, field in binding.items())


def _initial_generation(state, game):
    transition = state.get('initialWorldTransition', {})
    generation = transition.get('worldGeneration')
    after_game = transition.get('afterGame')
    if (transition.get('completed') is not True or not _valid_game(after_game) or after_game != game
            or type(generation) is not int or generation <= 0):
        raise ValueError('Qualification module evidence requires the completed initial world transition')
    return generation


def _proof(anchor, evidence):
    return {**copy.deepcopy(anchor), 'worldGeneration': evidence['worldGeneration'],
            'modules': {name: image['sha256'] for name, image in evidence['modules'].items()},
            'images': copy.deepcopy(evidence['modules'])}


def capture(session, edition):
    """Freeze module evidence once, after readiness and before subject actions."""
    state = session.state
    path = Path(session.dir) / _FILE
    if 'qualificationModules' in state or path.exists() or path.is_symlink():
        raise ValueError('Qualification module evidence was already recorded')
    backend = PlatformClient(session, time.monotonic() + 28)
    pins = _pins(state, edition)
    binding = _binding(state, edition)
    generation = _initial_generation(state, binding['game'])
    before = owned_world(backend)
    if (before['game'], before['runId'], before['worldGeneration']) != (binding['game'], binding['runId'], generation):
        raise ValueError('Owned game or initial world identity changed before qualification module capture')

    modules = mapped_images.collect(before['game'], pins, backend.end)
    if owned_world(backend) != before or _binding(state, edition) != binding:
        raise ValueError('Owned game or world changed during qualification module capture')

    evidence = {'schemaVersion': QUALIFICATION_MAPPED_IMAGE_EVIDENCE, **binding,
                'worldGeneration': before['worldGeneration'], 'modules': modules}
    backend.remaining()
    atomic_json(path, evidence)
    pin = {'file': _FILE, 'sha256': hashlib.sha256(_artifact(path)).hexdigest(), **binding}
    state['qualificationModules'] = pin
    state['qualificationModuleEvidenceVersion'] = QUALIFICATION_MAPPED_IMAGE_EVIDENCE
    session.save()
    return _proof(pin, evidence)


def _artifact(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not 0 < info.st_size <= _LIMIT):
        raise ValueError('Qualification module evidence must be a bounded, regular archive file')
    with path.open('rb') as stream:
        data = stream.read(_LIMIT + 1)
    if len(data) != info.st_size:
        raise ValueError('Qualification module evidence archive changed while reading')
    return data


def _file_identity(value):
    return (type(value) is dict and set(value) == {'device', 'inode', 'size', 'mtimeNs'}
            and all(type(field) is str and re.fullmatch(r'[0-9]{1,24}', field) for field in value.values())
            and int(value['size']) <= _MAX_IMAGE_SIZE)


def require_image(name, sha256, image, *, mapped_only=False):
    if type(image) is dict and image.get('basis') == _LEGACY_BASIS and not mapped_only:
        if (set(image) == {'path', 'sha256', 'fileIdentity', 'basis'}
                and image['sha256'] == sha256 and type(image['path']) is str
                and ntpath.isabs(image['path']) and ntpath.basename(image['path']).casefold() == name
                and _file_identity(image['fileIdentity'])):
            return
    else:
        try:
            mapped_images.require_image(name, sha256, image)
            return
        except ValueError as error:
            raise ValueError('Qualification module receipt has invalid image evidence for ' + name) from error
    raise ValueError('Qualification module receipt has invalid image evidence for ' + name)


def verify(directory, state, edition):
    """Validate archived evidence against the archived run, without querying a live machine."""
    from .qualification_run import archived_evidence_marker

    binding, pins = _binding(state, edition), _pins(state, edition)
    generation = _initial_generation(state, binding['game'])
    mapped = archived_evidence_marker(directory, state, 'qualification_modules.py',
                                     'qualificationModuleEvidenceVersion', 'QUALIFICATION_MAPPED_IMAGE_EVIDENCE',
                                     QUALIFICATION_MAPPED_IMAGE_EVIDENCE)
    version = QUALIFICATION_MAPPED_IMAGE_EVIDENCE if mapped else 1
    pin = state.get('qualificationModules')
    if (type(pin) is not dict or set(pin) != {*binding, 'file', 'sha256'} or pin.get('file') != _FILE
            or not _matches_binding(pin, binding)
            or type(pin.get('sha256')) is not str or not _SHA256.fullmatch(pin['sha256'])):
        raise ValueError('Missing or invalid run-bound qualification module evidence pin')
    data = _artifact(Path(directory) / _FILE)
    if hashlib.sha256(data).hexdigest() != pin['sha256']:
        raise ValueError('Qualification module evidence SHA-256 differs from its recorded pin')
    evidence = json.loads(data)
    if (type(evidence) is not dict or set(evidence) != {*binding, 'schemaVersion', 'worldGeneration', 'modules'}
            or type(evidence.get('schemaVersion')) is not int or evidence['schemaVersion'] != version
            or not _matches_binding(evidence, binding)
            or type(evidence.get('worldGeneration')) is not int or evidence['worldGeneration'] != generation):
        raise ValueError('Qualification module receipt has the wrong schema, run, game or world identity')
    modules = evidence['modules']
    if type(modules) is not dict or set(modules) != set(pins):
        raise ValueError('Qualification module receipt lacks the exact required module set')
    for name, sha256 in pins.items():
        require_image(name, sha256, modules[name], mapped_only=mapped)
    return _proof(pin, evidence)
