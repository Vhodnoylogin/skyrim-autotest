"""Opt-in owned-profile save/load. Mutations once; actual completion evidence."""
import copy
from contextlib import contextmanager, ExitStack
import hashlib
import os
from pathlib import Path
import re
import time

from .world_events import Events, WORLD_CHANGES, lifecycle, load_complete, world_changes
from .api_contract import supports
from .actor_domain import form
# Retain the load boundary even when reviewing an archive without its test module.
RESTART_WITH_SETTINGS = 'restart_with_fixture_subject_settings'
from .native_session import settings as native_settings
from .readiness_state import gameplay_ready, menus_block_gameplay


def declares_plain_load(args):
    """Identify a declared owned load without the persistence remap operation."""
    request = args.get('request', {})
    operation, action = args.get('operation'), request.get('action')
    return (request.get('scope') == 'owned-disposable-profile' and
            ((operation == 'input.perform' and action in ('load_game', 'restart_game')) or
             (operation == 'object.perform' and action == RESTART_WITH_SETTINGS)))


def uses_owned_saves(scenario):
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section, []):
            if step.get('tool') != 'platform':
                continue
            request = step.get('args', {}).get('request', {})
            if (request.get('action') in ('save_game', 'load_game', 'restart_game', RESTART_WITH_SETTINGS)
                    or request.get('observation') in ('save.state', 'lifecycle.state')):
                return True
    return False


def prepare_required_mapping_probe(session, target):
    """Capability opt-in alone must not require a save in a no-save new game."""
    scenario = session.state['scenario']
    npc = native_settings(session.state.get('configuration',{})).get('npcPersistence') is True
    required = npc or bool(scenario.get('fixture')) or uses_owned_saves(scenario)
    session.state['ownedSaveMappingRequired'] = required
    session.save()
    if required:
        prepare_mapping_probe(session, target)
    else:
        session.log('owned-save-mapping-probe-not-needed',
                    reason='No pinned fixture or declared owned save/load/restart operations; opt-in capability alone is not a fixture requirement',
                    runtimeSaveProtectionUnchanged=True)


def prepare_mapping_probe(session, target):
    """Stage a nonce or save-list witness before MO2 constructs the process's USVFS map."""
    import uuid
    from . import save_mapping
    state=session.state
    if state.get('game') or state.get('launchIntents',{}).get('game'):
        raise ValueError('Save mapping probe must precede game launch')
    if target.resolve()!=Path(state['ownedSaveDirectory']).resolve():
        raise ValueError('Mapping probe outside owned save directory')
    configuration = state.get('configuration', {})
    fixture = state.get('fixture') or state.get('scenario', {}).get('fixture')
    vr_nonce = (configuration.get('game_edition') == 'vr' and 'vr_save_mapping' in configuration and not fixture)
    if vr_nonce:
        from .vr_save_mapping import staged_pins
        staged_pins(configuration['vr_save_mapping'])
    native_nonce = (native_settings(configuration).get('npcPersistence') is True or
                    (configuration.get('game_edition') == 'se' and
                     configuration.get('allow_owned_save_load') is True and not fixture))
    if vr_nonce or native_nonce:
        marker, nonce = uuid.uuid4().hex, uuid.uuid4().hex
        challenge = target / ('Autotest_Map_' + marker + '.probe')
        with challenge.open('xb') as stream:
            stream.write(nonce.encode('ascii'))
        probe = {'kind': save_mapping.VR_NONCE_MODE if vr_nonce else 'native-nonce/1',
                 'marker': marker, 'nonce': nonce, 'sha256': hashlib.sha256(nonce.encode('ascii')).hexdigest()}
    else:
        if not fixture or not fixture.get('saveStem'):
            raise ValueError('Pinned owned fixture needed for save mapping challenge')
        challenge = _copy_probe(target, fixture['saveStem'], fixture['essSha256'])
        probe = {'stem': challenge.stem, 'sha256': fixture['essSha256']}
    probe.update(path=str(challenge.resolve()), preparedAt=time.time(), preparedBeforeLaunch=True)
    state['ownedSaveMappingProbe'] = probe
    session.save()
    session.log('owned-save-mapping-probe-prepared', probe=probe)


def _copy_probe(target, stem, digest, size=None):
    """Stream the pinned ESS for both first launch and replacement listeners."""
    from shutil import copyfileobj
    from uuid import uuid4

    if not isinstance(stem, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', stem):
        raise ValueError('Invalid save mapping fixture name')
    challenge = target / ('Autotest_Map_' + uuid4().hex + '.ess')
    with _open_save(target / (stem + '.ess')) as source:
        length = os.fstat(source.fileno()).st_size
        if length > 256 * 1024**2 or (size is not None and length != size) or source.read(13) != b'TESV_SAVEGAME':
            raise ValueError('Owned mapping fixture size/header mismatch')
        source.seek(0)
        with challenge.open('xb') as destination:
            copyfileobj(source, destination, length=1024**2)
    _check_probe(challenge, digest)
    return challenge


def _check_probe(challenge, digest):
    with _open_save(challenge) as stream:
        if os.fstat(stream.fileno()).st_size > 256 * 1024**2 or hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise ValueError('Owned mapping probe changed')


def save_listing(state, result, stem, *, detail=False, alias_only=False):
    """Use the engine's own folder, and require an unambiguous filter result."""
    import ntpath
    from .save_mapping import ALIAS

    entries = result.get('saves') if type(result) is dict else None
    count = int(stem is not None)
    if (type(entries) is not list or len(entries) != count or result.get('truncated') is not False
            or any(type(result.get(k)) is not int or result[k] != count for k in ('count', 'returned'))
            or count and (type(entries[0]) is not dict or entries[0].get('name') != stem)
            or detail and (not count or result.get('metaAvailable') is not True or type(entries[0].get('meta')) is not dict)):
        raise ValueError('Native save list cannot read exact owned save or mapping probe')
    paths = [] if alias_only else [state.get('ownedSaveDirectory') or ntpath.join(state['testProfile'], 'saves')]
    logs = state['configuration'].get('skse_logs')
    if logs:
        paths.append(ntpath.join(ntpath.dirname(logs), ALIAS))
    observed = result.get('dir')
    if (type(observed) is not str or not ntpath.isabs(observed) or
            ntpath.normcase(ntpath.normpath(observed)) not in {ntpath.normcase(ntpath.normpath(p)) for p in paths}):
        raise ValueError('Native save directory differs from the owned profile or MO2 alias')
    return entries[0] if count else None


def require_clean_save(row):
    check = row.get('pluginCheck') if type(row) is dict else None
    if (type(check) is not dict or check.get('status') != 'clean' or type(check.get('missingCount')) is not int
            or check['missingCount'] != 0 or check.get('missingPlugins') != []):
        raise ValueError('DevBench did not confirm a clean plugin list: ' + str(check)[:512])


def load_request(state, stem, *, fixture=False, se_restart=False):
    """A strict native load must use the engine folder. Never retry with a dir override."""
    from .save_mapping import NATIVE_ALIASES
    request = {'action': 'load', 'name': stem}
    if supports(state, 'savePlugins'):
        request['requirePlugins'] = True
    elif state.get('devbenchFeatures', {}).get('savePlugins', False) is None:
        raise ValueError('Incomplete DevBench plugin checks; refusing an unchecked load')
    elif not (fixture or se_restart or state.get('ownedSaveMappingProbe', {}).get('kind') in NATIVE_ALIASES):
        request['dir'] = state['ownedSaveDirectory']
    return request


def check_load(state, request, call):
    if request.get('requirePlugins'):
        stem = request['name']
        listing = call('game', {'action': 'list', 'filter': stem, 'limit': 2, 'checkPlugins': True})
        require_clean_save(save_listing(state, listing, stem))
        if not supports(state, 'savePlugins'):
            raise ValueError('DevBench plugin check changed before load')


def check_ack(request, reply):
    strict = request.get('requirePlugins') is True
    if (type(reply) is not dict or reply.get('queued') is not True or reply.get('name') != request['name']
            or reply.get('action', None if strict else 'load') != 'load'):
        raise ValueError('Owned load acknowledgement unavailable; never replay')
    if strict:
        require_clean_save(reply)


def verify_mo2_save_mapping(backend, target, observed):
    """Read the prelaunch nonce through the game's default virtual directory."""
    import configparser
    from . import save_mapping
    state=backend.s.state
    if state.get('environmentLease', {}).get('ownedSaves'):
        probe = state['environmentLease']['mapping']
        expected = Path(state['configuration']['skse_logs']).parent / save_mapping.ALIAS
        receipt = save_mapping.read_probe(backend, probe['marker'], probe['nonce'], expected)
        backend.s.log('owned-save-virtual-mapping-verified', nativeReceipt=receipt, basis='Bridge and DevBench',
                      marker='Autotest_Map_' + probe['marker'], game=state['game'],
                      launchOperationId=state['environmentLease']['launchOperationId'])
        return
    settings=configparser.ConfigParser(interpolation=None)
    settings.read(target.parent/'settings.ini',encoding='utf-8-sig')
    if not all(settings.getboolean('General',key,fallback=False) for key in ('LocalSaves','LocalSettings')):
        raise ValueError('MO2 save mapping requires owned local saves/settings')
    probe=state.get('ownedSaveMappingProbe',{})
    kind = probe.get('kind')
    if kind in ('native-nonce/1', save_mapping.VR_NONCE_MODE):
        marker,nonce=probe.get('marker'),probe.get('nonce')
        if (not isinstance(marker,str) or not re.fullmatch(r'[0-9a-f]{32}',marker) or
                not isinstance(nonce,str) or not re.fullmatch(r'[0-9a-f]{32}',nonce) or
                probe.get('preparedBeforeLaunch') is not True):raise ValueError('Invalid prelaunch native nonce')
        challenge=target/('Autotest_Map_'+marker+'.probe')
        if Path(probe.get('path', '')).resolve() != challenge.resolve():
            raise ValueError('Owned mapping nonce path changed')
        with _open_save(challenge, share_read=True) as stream:
            observed_bytes = stream.read(33)
            if observed_bytes != nonce.encode('ascii') or hashlib.sha256(observed_bytes).hexdigest() != probe.get('sha256'):
                raise ValueError('Owned mapping nonce changed')
            if kind == save_mapping.VR_NONCE_MODE or (state['configuration'].get('game_edition') == 'se' and supports(state, 'saveFiles')):
                expected = Path(state['configuration']['skse_logs']).parent / save_mapping.ALIAS
                receipt = save_mapping.read_probe(backend, marker, nonce, expected)
                backend.s.log('owned-save-virtual-mapping-verified', probe=probe, nativeReceipt=receipt,
                              basis='Process read the prelaunch nonce through the default MO2 local-save alias')
                return
        receipt=backend.call('npc_persistence',{'action':'mapping_probe','marker':marker,'nonce':nonce,
            'timeoutMs':max(1,min(3000,int(backend.remaining()*1000)))})
        expected=Path(state['configuration']['skse_logs']).parent/observed
        if (not isinstance(receipt,dict) or receipt.get('protocol')!='npc-save-mapping/1' or
                type(receipt.get('pid')) is not int or receipt.get('pid')!=state['game']['pid'] or
                receipt.get('marker')!=marker or receipt.get('nonce')!=nonce or receipt.get('exactBytes')!=32 or
                type(receipt.get('exactBytes')) is not int or
                receipt.get('readOnly') is not True or Path(receipt.get('nativeDirectory','')).resolve()!=expected.resolve()):
            raise ValueError('Native USVFS read did not prove owned prelaunch save mapping')
        backend.s.log('owned-save-virtual-mapping-verified',probe=probe,nativeReceipt=receipt,
            basis='random32-byte prelaunch owned nonce read through native default save directory')
        return
    marker=probe.get('stem','')
    if (not re.fullmatch(r'Autotest_Map_[0-9a-f]{32}',marker) or probe.get('preparedBeforeLaunch') is not True or
            Path(probe.get('path','')).resolve()!=(target/(marker+'.ess')).resolve()):
        raise ValueError('Owned prelaunch save mapping probe unavailable')
    _check_probe(target / (marker + '.ess'), probe['sha256'])
    expected = Path(state['configuration']['skse_logs']).parent / observed
    during = backend.call('game', {'action': 'list', 'filter': marker, 'limit': 2, 'detail': True})
    save_listing(state, during, marker, detail=True, alias_only=True)
    backend.s.log('owned-save-virtual-mapping-verified',ownedDirectory=str(target),nativeSetting=observed,
                  logicalDirectory=str(expected),probe=probe,nativeEnumeration=during,
                  basis='prelaunch unique owned pinned ESS enumerated/header-read through default game directory; observed USVFS mapping, not atomic filesystem contract')


def _owned_directory(state):
    from .profile_cache import regular_tree
    if state.get('configuration', {}).get('allow_owned_save_load') is not True:
        raise ValueError('Owned save/load is not enabled for this executor')
    profile = Path(state['testProfile'])
    lease = state.get('environmentLease', {})
    if state['configuration'].get('bridge_environment'):
        target = Path(state['configuration']['profiles']) / ('Autotest-' + state['id']) / 'saves'
        if (not lease.get('ownedSaves') or lease['state'] != 'prepared' or profile != target.parent
                or lease['profile'] != state['testProfileName'] or profile.name != lease['profile']
                or Path(lease['saveDirectory']) != target or Path(state['ownedSaveDirectory']) != target):
            raise ValueError('Owned save directory differs from Bridge lease')
        return target
    expected = Path(state['configuration']['profiles']).resolve() / state['testProfileName']
    if (not state['testProfileName'].startswith('Autotest-') or profile.resolve() != expected or
            profile.name == state['preflight']['profile']):
        raise ValueError('Save scope is not the owned disposable profile')
    regular_tree(profile)
    target = profile / 'saves'
    if Path(state['ownedSaveDirectory']).resolve() != target.resolve() or not target.is_dir():
        raise ValueError('Owned save directory mismatch')
    return target


def directory(backend):
    from .save_mapping import NATIVE_ALIASES

    target = _owned_directory(backend.s.state)
    observed = backend.pap('Utility', 'GetINIString', ['sLocalSavePath:General'])
    if isinstance(observed,str) and observed.casefold().replace('/','\\')=='__mo_saves\\':
        verify_mo2_save_mapping(backend,target,observed)
    elif backend.s.state.get('ownedSaveMappingProbe', {}).get('kind') in NATIVE_ALIASES:
        raise ValueError('Nonce verification requires the native MO2 local-save alias')
    elif not isinstance(observed, str) or Path(observed).resolve() != target.resolve():
        raise ValueError('Native save path does not match owned disposable directory')
    return target


@contextmanager
def _open_save(path, *, share_read=False):
    """Keep writes and replacement out of an active Windows proof."""
    import stat
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
            or share_read and info.st_nlink != 1):
        raise ValueError('Save file is a link or not regular')
    from .save_custody import _open_regular
    with _open_regular(path, share_read=share_read) as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError('Save file changed while opening')
        yield stream


def pair(directory, stem, *, allow_pending=True):
    """Hash both quiescent files, allowing incomplete pairs during live operations."""
    if not isinstance(stem, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', stem):
        raise ValueError('Owned save stem is not a flat safe name')
    paths = [directory / (stem + '.' + ext) for ext in ('ess', 'skse')]
    if allow_pending and any(not p.is_file() for p in paths):
        return None
    result = {}
    try:
        with ExitStack() as stack:
            for p in paths:
                stream = stack.enter_context(_open_save(p))
                # Keep the first file handle locked while hashing the second.
                digest = hashlib.sha256()
                header, size = b'', 0
                while chunk := stream.read(1024*1024):
                    if not size: header = chunk[:13]
                    size += len(chunk)
                    if size > 256*1024*1024: raise ValueError('Owned save exceeds bounded size')
                    digest.update(chunk)
                if not header.startswith(b'TESV_SAVEGAME' if p.suffix == '.ess' else b'SKSE'):
                    raise ValueError('Owned save/cosave header invalid')
                result[p.suffix[1:]] = {'sha256': digest.hexdigest(), 'bytes': size}
    except OSError as error:
        if allow_pending and (isinstance(error, FileNotFoundError) or getattr(error, 'winerror', 0) in (32, 33)):
            return None
        raise
    return result


def archived_pair(directory, stem):
    """Read an archived pair without treating an OS read error as a byte mismatch."""
    try:
        return pair(directory, stem, allow_pending=False)
    except OSError as error:
        raise ValueError(f'Archived ESS/SKSE pair could not be read: {error}') from error


class BoundSession:
    def __init__(self, backend): self.backend = backend
    def __getattr__(self, name): return getattr(self.backend.s, name)
    def tool(self, name, args, timeout=12, deadline=None):
        return self.backend.s.tool(name, args, timeout=min(timeout, self.backend.remaining()), deadline=self.backend.end)
    def phase(self, name, seconds=120):
        return self.backend.s.phase(name,min(seconds,self.backend.remaining()))


def saved(backend, tag):
    return _saved_pair(backend.s.state, directory(backend), tag)


def _bridge_pairs(state):
    from types import SimpleNamespace
    from . import bridge_environment as env
    lease = state['environmentLease']
    if lease.get('checkpointLaunchOperationId') == lease['launchOperationId']:
        rows = lease['pairs']
    else:
        token = Path(state['configuration']['bridge_token']).read_text().strip()
        rows = env.save_candidates(SimpleNamespace(state=state), token, lease['launchOperationId'])
    return {row['saveStem']:{ext:dict(sha256=row[ext+'Sha256'], bytes=row[ext+'Bytes'])
                             for ext in ('ess','skse')} for row in rows}


def _writing_pairs(state):
    """Only a pending save may wait for an incomplete observation."""
    from .bridge_environment import IncompleteSnapshot
    try:
        return _bridge_pairs(state)
    except IncompleteSnapshot:
        return None


def _saved_pair(state, target, tag):
    record = state.get('ownedSaves', {}).get(tag)
    if not record or record.get('completed') is not True:
        raise ValueError('No completed attempt-owned save for this tag')
    actual = (_bridge_pairs(state).get(record['stem']) if state.get('environmentLease', {}).get('ownedSaves')
              else pair(target, record['stem']))
    if actual is None or actual != record['files']:
        raise ValueError('Completed owned save changed or is still being written')
    return record


def _verify_restart_save_mapping(backend, target, marker):
    """Enumerate a new probe through the process's default path before Papyrus is ready."""
    result = backend.call('game', {'action': 'list', 'filter': marker, 'limit': 2, 'detail': True})
    save_listing(backend.s.state, result, marker, detail=True)
    actual = Path(result['dir']).resolve()
    backend.s.log('owned-se-restart-save-mapping-verified', game=backend.s.state['game'],
                  directory=str(actual), marker=marker)


def _restart_load_baseline(backend, tag, listener_cursor, mapping_marker):
    """Reconcile the replacement listener from zero before dispatching the owned save."""
    state = backend.s.state
    restart = state['gameRestartTransition']
    game = copy.deepcopy(state['game'])
    if restart.get('stage') != 'loading' or game != restart.get('afterGame'):
        raise ValueError('Replacement game is not admitted for the owned load')
    events = Events(backend, 0, save_action={'operation': 'restart-baseline', 'tag': tag})
    observed = events.read()
    if (events.cursor < listener_cursor or any(lifecycle(event) in WORLD_CHANGES
                                               for event in observed)):
        raise ValueError('Replacement listener differs from its startup checkpoint or changed worlds before owned load')
    if mapping_marker is not None:
        menu = [event['data'].get('opening') for event in observed if event['topic'] == 'menu'
                and event.get('data', {}).get('name') == 'Main Menu']
        if not menu or menu[-1] is not True:
            raise ValueError('Replacement SE Main Menu closed before the owned load')
    baseline = {'game': game, 'port': state['port'], 'cursor': events.cursor,
                'restartOrdinal': restart['ordinal'], 'listenerCursor': listener_cursor}
    if mapping_marker is not None:
        baseline['mappingMarker'] = mapping_marker
    backend.s.log('owned-restart-load-baseline', runId=state['id'], saveTag=tag, baseline=baseline)
    return baseline


def _scene_and_menus(backend):
    return (backend.call('inspect', {'kind':'scene'}),
            backend.call('menu', {'action':'list','includeFlags':True}))


def _ready_cell(scene, menus):
    if not gameplay_ready(scene, menus):
        return None
    cell = scene['cell']
    try:
        return {'editorId':cell['editorId'], 'formId':form(cell.get('formId'))}
    except ValueError:
        return None


def _saved_destination(state, record):
    if 'cell' in record:
        return record['cell']
    # Older records did not capture the save cell. Retain their original
    # named-cell requirement without treating a missing ID as a wildcard.
    cell = state.get('scenario', {}).get('cell')
    if not isinstance(cell, str) or not re.fullmatch(r'[A-Za-z0-9_]+', cell) or cell == 'VRPlayroom01':
        raise ValueError('Legacy owned save has no declared gameplay cell')
    return {'editorId':cell}


def _destination_matches(scene, menus, destination):
    if 'formId' in destination:
        return _ready_cell(scene, menus) == destination
    return gameplay_ready(scene, menus, destination['editorId'])


def _save_world_changed(event):
    return (event.get('topic') == 'scene.cellLoaded' or
            lifecycle(event) in WORLD_CHANGES)


def perform(backend, req, restart_prepare=None):
    from .initial_world import guard_checkpoint

    b, state, tag = backend, backend.s.state, req['saveTag']
    target = directory(b)
    records = state.setdefault('ownedSaves', {})
    if req['action'] == 'save_game':
        if tag in records or len(records) >= 8:
            raise ValueError('Owned save tag already used or limit8 reached; no replay')
        marker = 'Autotest_' + state['id'].replace('-', '_') + '_' + tag.replace('-', '_')
        delegated = bool(state.get('environmentLease', {}).get('ownedSaves'))
        if (any(stem.startswith(marker) for stem in _bridge_pairs(state)) if delegated else any(target.glob(marker + '*'))):
            raise ValueError('Attempt-owned save name already exists')
        scene, menus = _scene_and_menus(b)
        cell = _ready_cell(scene, menus)
        if cell is None or state.get('gameplayBootstrap', {}).get('completed') is not True:
            reason = 'Owned save requires a ready named cell with an exact form ID'
            if menus_block_gameplay(menus):
                names = menus.get('openMenus') if isinstance(menus, dict) else None
                reason += f'. Menu guard blocked saving. Open menus {str(names)[:256]}'
            elif cell is not None:
                reason += '. Gameplay startup is incomplete'
            raise ValueError(reason)
        source = guard_checkpoint(b)
        action = {'operation': 'save', 'tag': tag}
        events = Events(b, source['cursor'], save_action=action)
        save = {'action': 'save', 'name': marker}
        record = {'requestedStem': marker, 'completed': False, 'ownedByAttempt': True,
                  'cell': cell, 'sourceGame': source['game'], 'sourceWorldGeneration': source['worldGeneration'],
                  'sourceWorld': source, 'saveRequest': save}
        records[tag] = record
        b.s.save()
        b.s.log('owned-save-intent', runId=state['id'], saveTag=tag, source=source, cell=cell, request=save)
        ack = b.call('game', save)
        if (type(ack) is not dict or ack.get('queued') is not True or ack.get('name', marker) != marker
                or ack.get('action', 'save') != 'save'):
            raise ValueError('Owned save acknowledgement unavailable; never replay')
        record['saveAcknowledgement'] = copy.deepcopy(ack)
        b.s.save()
        saved_event, last, stable = None, None, None

        def watch_save():
            nonlocal saved_event
            for event in events.read():
                if _save_world_changed(event):
                    raise ValueError('World changed while saving')
                if lifecycle(event) == 'saveGame':
                    if saved_event is not None:
                        raise ValueError('Repeated native save events; owned pair provenance is ambiguous')
                    saved_event = event

        while True:
            watch_save()
            if delegated:
                candidates = _writing_pairs(state)
                if candidates is None:
                    last = stable = None
                    b.pause(.25)
                    continue
                paths = [target / (stem + '.ess') for stem in candidates]
            else:
                paths = target.glob(marker + '*.ess')
            matches = [p for p in paths
                       if p.stem == marker or p.stem.startswith(marker + '_')]
            if len(matches) > 1: raise ValueError('Ambiguous attempt-owned save stem')
            current = ((candidates[matches[0].stem] if delegated else pair(target, matches[0].stem))
                       if matches else None)
            if saved_event is not None and current is not None:
                stable = stable if current == last and stable is not None else time.monotonic()
                if time.monotonic() - stable >= 1:
                    if (_ready_cell(*_scene_and_menus(b)) != cell or
                            source['game'] != state.get('game') or source['worldGeneration'] != state.get('ownedWorldGeneration')):
                        raise ValueError('World changed while saving')
                    watch_save()
                    if delegated:
                        final = _writing_pairs(state)
                        if final is None:
                            last = stable = None
                            b.pause(.25)
                            continue
                        confirmed = final.get(matches[0].stem)
                    else:
                        confirmed = pair(target, matches[0].stem)
                    if confirmed != current:
                        raise ValueError('Owned save pair changed during final world confirmation')
                    record.update(stem=matches[0].stem, completed=True, files=current, saveEvent=copy.deepcopy(saved_event),
                                  eventCursor=events.cursor,
                                  completionBasis='SKSE save event + stable owned ESS/SKSE pair + unchanged gameplay cell')
                    b.s.save()
                    b.s.log('owned-save-completed', runId=state['id'], saveTag=tag, record=copy.deepcopy(record))
                    return observe(b, {'observation':'save.state', 'saveTag':tag})
            else: stable = None
            last = current
            b.pause(.2)
    record = _saved_pair(state, target, tag)
    if state.get('ownedLoadTransition',{}).get('completed') is False:
        raise ValueError('Previous owned load is incomplete; no replay')
    from .photography import before_owned_load
    before_owned_load(b)
    destination = _saved_destination(state, record)
    restarting = req['action'] in ('restart_game', 'restart_with_fixture_subject_settings')
    se = state.get('configuration', {}).get('game_edition') == 'se'
    se_restart = se and restarting
    if not restarting:
        load = load_request(state, record['stem'])
        check_load(state, load, b.call)
    load_settings = None
    if se:
        # Papyrus cannot be relied on while a native dialog blocks the new
        # process at Main Menu. Read GMSTs in the running source world. The
        # destination must still present the exact text and buttons twice.
        from . import load_modal
        load_settings = load_modal.prepare(b)
    _saved_pair(state, target, tag)
    source = guard_checkpoint(b)
    cursor, previous_game = source['cursor'], source['game']
    old_tags = sorted(state.get('platformReferences', {}))
    state.setdefault('invalidatedReferenceTags', []).extend(old_tags)
    state['platformReferences'] = {}
    state['invalidatedRuntimeItemTags']=sorted(set(state.get('invalidatedRuntimeItemTags',[]))|set(state.get('runtimeItems',{})))
    state['runtimeItems']={}
    # Keep creation/uncertainty evidence, but never use pre-load dynamic IDs in
    # the newly loaded world. Stable plugin/local-ID snapshots resolve afresh.
    for fixture in state.get('seGameplayFixtures', {}).values():
        fixture.update(status='invalidated-by-load', invalidatedBySaveTag=tag)
    b.s.invalidate_probe_reference('owned save load requested')
    state['gameplayBootstrap']['completed'] = False
    history=state.setdefault('ownedLoadHistory',[])
    transition = {'saveTag':tag, 'completed':False, 'beforeGame':previous_game,'ordinal':len(history)+1,
                  'beforeWorld':source,
                  'destinationCell':copy.deepcopy(destination), 'oldReferenceTags':old_tags,
                  'cursorBefore':cursor, 'probeInvalidatedAtLoad':state.get('probeObjectLive') is False}
    state['ownedLoadTransition'] = transition
    history.append(copy.deepcopy(transition))
    b.s.save()
    if state.get('hardwareFrame'): b.call('driver', {'action':'release'})
    if restarting:
        from .game_restart import start
        marker = None
        listener_cursor = 0
        if se_restart and not state.get('environmentLease', {}).get('ownedSaves'):
            ess = record['files']['ess']
            marker = _copy_probe(target, record['stem'], ess['sha256'], ess['bytes']).stem
        if restart_prepare is None:start(b)
        else:start(b,before_launch=restart_prepare)
        if se:
            from .startup_ui import listener_baseline
            _, listener_cursor = listener_baseline(BoundSession(b), state['seStartupAdmission']['cursor'], deadline=b.end)
            if state.get('environmentLease', {}).get('ownedSaves'):
                marker = 'Autotest_Map_' + state['environmentLease']['mapping']['marker']
                verify_mo2_save_mapping(b, _owned_directory(state), '__MO_Saves')
            else:
                _verify_restart_save_mapping(b, _owned_directory(state), marker)
            _saved_pair(state, target, tag)
        else:
            from .bootstrap import prepare_startup_screen
            prepare_startup_screen(BoundSession(b), deadline=b.end)
            saved(b,tag) # Reverify the exact owned pair and native mapping in the new process.
        transition['restartBaseline'] = _restart_load_baseline(b, tag, listener_cursor, marker)
        cursor = transition['restartBaseline']['cursor']
        transition['cursorBefore']=cursor
        transition['restartRequested']=True
        b.s.save()
        BoundSession(b).phase('gameplay-owned-restart-load',b.remaining())
        load = load_request(state, record['stem'], se_restart=se_restart)
        check_load(state, load, b.call)
    # Persist the exact request before the one native dispatch.
    transition['loadIntent'] = {'game': copy.deepcopy(state['game']), 'saveTag': tag,
        'stem': record['stem'], 'files': copy.deepcopy(record['files']), 'request': load,
        'destinationCell': copy.deepcopy(destination), 'directory': state['ownedSaveDirectory'],
        'requestAttempted': True, 'acknowledged': False}
    b.s.save()
    b.s.log('owned-load-intent', runId=state['id'], ordinal=transition['ordinal'], source=source,
            cursorBefore=cursor, intent=copy.deepcopy(transition['loadIntent']))
    receipt = b.call('game', load)
    check_ack(load, receipt)
    transition['loadIntent'].update(acknowledged=True, receipt=copy.deepcopy(receipt))
    b.s.save()
    events = Events(b, cursor, save_action={'operation': 'load', 'tag': tag})
    completed_events, observer_events = [], []
    while True:
        batch = events.read()
        observer_events.extend(event for event in batch if event.get('topic') == 'world_observer.lifecycle')
        completed_events.extend(world_changes(batch))
        if load_complete(completed_events):
            break
        if se and any(
                event.get('topic') == 'menu' and event.get('data', {}).get('name') == 'MessageBoxMenu'
                and event['data'].get('opening') is True for event in batch):
            from .fixture_confirmation import confirm_pending_owned_load
            if not confirm_pending_owned_load(b, transition, record):
                from . import load_modal
                load_modal.handle(b, transition, load_settings)
        b.pause(.2)
    from .bootstrap import wait_gameplay_ready
    proxy = BoundSession(b)

    def watch_settle():
        batch = events.read()
        for event in batch:
            if lifecycle(event) in WORLD_CHANGES:
                raise ValueError('Additional world transition during owned load readiness')
            if event.get('topic') == 'world_observer.lifecycle':
                observer_events.append(event)
        return batch

    # Only the ordered load events above admit a late VR prompt. Never install
    # this callback for a new game, an imported fixture or routine gameplay.
    def answer_owned_modal():
        from .fixture_confirmation import confirm_pending_owned_load
        return confirm_pending_owned_load(b, transition, record, after_load=True)

    allow_prompt = not se and state['configuration'].get('owned_fixture_confirmation')
    wait_gameplay_ready(proxy, destination['editorId'], False, deadline=b.end, lifecycle_poll=watch_settle,
                        owned_modal=answer_owned_modal if allow_prompt else None)
    scene, menus = _scene_and_menus(b)
    if not _destination_matches(scene, menus, destination):
        raise ValueError('Owned load did not return to the saved gameplay cell')
    if (state['game'] != previous_game)!=restarting:
        raise ValueError('Owned load/restart process identity does not match requested transition')
    state['gameplayBootstrap'].update(completed=True, scene=scene, menus=menus)
    from .platform import initialize_controllers
    try:
        initialize_controllers(proxy, state.get('configuration', {}))
        scene, menus = _scene_and_menus(b)
        if (not _destination_matches(scene, menus, destination) or
                any(event['topic'] == 'scene.cellLoaded' and event.get('data', {}).get('cell') != destination['editorId']
                    for event in watch_settle())):
            raise ValueError('Owned load destination changed during final readiness')
        b.remaining()
    except Exception:
        state['gameplayBootstrap']['completed'] = False
        b.s.save()
        raise
    state['gameplayBootstrap'].update(loadedOwnedSave=tag, scene=scene, menus=menus)
    state['ownedWorldGeneration'] = state.get('ownedWorldGeneration', 0)+1
    transition.update(completed=True, afterGame=copy.deepcopy(state['game']), cursor=events.cursor,
                      events=completed_events, observerLifecycleEvents=observer_events,
                      worldGeneration=state['ownedWorldGeneration'], scene=scene, menus=menus)
    history[-1]=copy.deepcopy(transition)
    b.s.log('owned-load-completed',runId=state.get('id'),transition=copy.deepcopy(transition))
    if restarting:
        from .restart_budget import update
        update(state,completed=True,stage='completed',afterGame=copy.deepcopy(state['game']),
               loadTransition=copy.deepcopy(transition))
    b.s.save()
    return _load_evidence(state, transition, True)


def observe(backend, req):
    b, state = backend, backend.s.state
    if req['observation'] == 'save.state':
        record = saved(b, req['saveTag'])
        return {'save':{'completed':True, 'ownedByAttempt':True,
                        'essSha256':record['files']['ess']['sha256'], 'skseSha256':record['files']['skse']['sha256'],
                         'stem':record['stem'], 'cell':record.get('cell'), 'basis':record['completionBasis']}}
    directory(b)
    transition = state.get('ownedLoadTransition', {})
    if transition.get('completed') is not True or transition.get('saveTag') != req['afterSaveTag']:
        raise ValueError('No completed matching owned load transition')
    b.guard_world()
    scene, menus = _scene_and_menus(b)
    b.guard_world()
    if state.get('ownedLoadTransition') is not transition:
        raise ValueError('Owned load transition changed during lifecycle observation')
    destination = transition.get('destinationCell') or _saved_destination(state, {})
    ready = (_destination_matches(scene, menus, destination)
             and state.get('gameplayBootstrap',{}).get('completed') is True)
    b.s.save()
    return _load_evidence(state, transition, ready)


def _load_evidence(state, transition, ready):
    invalidated = (transition.get('probeInvalidatedAtLoad') is True and
                   all(tag not in state.get('platformReferences', {}) and
                       tag in state.get('invalidatedReferenceTags', []) for tag in transition['oldReferenceTags']))
    return {'lifecycle':{'worldReady':ready, 'pidChanged':state['game'] != transition['beforeGame'],
                         'generationChanged':len(transition['events']) == 2,
                         'oldReferenceTagsInvalidated':invalidated,
                         'destinationCell':transition.get('destinationCell') or _saved_destination(state, {}),
                         'worldGeneration':transition['worldGeneration'], 'invalidatedTags':transition['oldReferenceTags'],
                         'basis':'ordered native pre/postLoadGame and common gameplay readiness; executor epoch, not atomic engine generation'}}
