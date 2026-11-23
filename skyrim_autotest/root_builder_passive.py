"""Pinned passive Root Builder presence for a cold-owned portable SE instance.

No root deployment, plugin execution, cache clearing or third-party patching.
The two native MO2 INI settings are staged only after a durable ordinary backup.
This source candidate requires independent exact-platform qualification.
"""
import configparser
import copy
import hashlib
import os
from pathlib import Path
import re
import stat
import time

from . import native, root_builder as rb, se_official_profile
from .copied_profile import FILES, _rows

MODE = 'se-passive-5.1.1'
PROOF = 'cold-portable-native-ini/1'
REQUIRED = {'migrated': 'true', 'copyfiles': '**', 'linkfiles': '', 'usvfsfiles': ''}
OFF = {'autobuild': 'false', 'redirect': 'false'}
PROCESS_NAMES = {'modorganizer.exe', 'skyrimse.exe', 'skse64_loader.exe', 'skyrimvr.exe', 'sksevr_loader.exe',
                 'vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe', 'vrstartup.exe', 'vrdashboard.exe',
                 'vrwebhelper.exe', 'vrprismhost.exe'}


def configuration(value):
    fields = {'mode', 'pluginTreeSha256', 'dataTreeSha256', 'loaderSha256', 'mo2ExeSha256', 'settingsProof', 'mutableGameFiles'}
    if (type(value) is not dict or not fields <= value.keys() <= fields | {'officialContent'}
            or value.get('mode') != MODE or value.get('settingsProof') != PROOF):
        raise ValueError('Explicit passive SE mode, exact pins and cold native-INI proof required')
    if 'officialContent' in value and type(value['officialContent']) is not bool:
        raise ValueError('Passive official Skyrim registration requires a boolean policy')
    if value['pluginTreeSha256'] != rb.SUPPORTED_PLUGIN_SHA256:
        raise ValueError('Passive mode requires the audited Root Builder 5.1.1 package')
    for name in ('dataTreeSha256', 'loaderSha256', 'mo2ExeSha256'):
        if type(value[name]) is not str or not re.fullmatch('[0-9a-f]{64}', value[name]):
            raise ValueError('Exact lowercase SHA256 pin required: ' + name)
    names = value['mutableGameFiles']
    if (type(names) is not list or len(names) > 32 or
            any(type(name) is not str or not re.fullmatch(r'[A-Za-z0-9_. -]{1,128}\.log', name) or name.startswith('.') for name in names) or
            len({name.casefold() for name in names}) != len(names)):
        raise ValueError('Mutable game outputs require explicit distinct root-level .log filenames')
    return copy.deepcopy(value)


def _ini(path):
    parser = configparser.ConfigParser(interpolation=None, strict=True, delimiters=('=',))
    parser.optionxform = str
    parser.read_string(Path(path).read_text(encoding='utf-8-sig'))
    if any(key.casefold().startswith('rootbuilder\\') for key in parser.defaults()):
        raise ValueError('Inherited DEFAULT Root Builder settings are not native Plugins settings')
    if [name for name in parser.sections() if name.casefold() == 'plugins'] != ['Plugins']:
        raise ValueError('One exact native Plugins section is required')
    settings = {}
    for key, value in parser.items('Plugins'):
        if key.casefold().startswith('rootbuilder\\'):
            name = key.split('\\', 1)[1].casefold()
            if name in settings:
                raise ValueError('Case-ambiguous Root Builder INI setting')
            settings[name] = value.strip()
    for key, expected in REQUIRED.items():
        if settings.get(key, '').lower() != expected:
            raise ValueError('Passive mode requires existing audited Root Builder setting: ' + key)
    if settings.get('enabled', 'true').lower() != 'true':
        raise ValueError('Passive proof requires the enabled audited plugin, not a guessed disabled state')
    return settings


def stage_text(text):
    headers = list(re.finditer(r'(?m)^[ \t]*\[([^\]\r\n]+)\][ \t]*\r?$', text))
    matches = [index for index, match in enumerate(headers) if match[1] == 'Plugins']
    if len(matches) != 1:
        raise ValueError('Cannot stage without one exact local Plugins section')
    index = matches[0]
    start = headers[index].end()
    end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
    section = text[start:end]
    for key, wanted in OFF.items():
        pattern = re.compile(r'(?im)^[ \t]*RootBuilder\\' + key + r'[ \t]*=.*$')
        line = 'RootBuilder\\' + key + '=' + wanted
        if pattern.search(section):
            section = pattern.sub(lambda _: line, section)
        else:
            section = '\n' + line + '\n' + section
    return text[:start] + section + text[end:]


def _off(path):
    settings = _ini(path)
    if any(settings.get(key, '').lower() != expected for key, expected in OFF.items()):
        raise ValueError('Root Builder autobuild/redirect are not explicitly false')
    return settings


def _evidence(session, source, name):
    """Retain one exact bounded startup input, including failed boot evidence."""
    source = rb._safe(Path(source))
    before = rb._hash(source)
    with source.open('rb') as stream:
        raw = stream.read(before['size'] + 1)
    facts = {'sha256': hashlib.sha256(raw).hexdigest(), 'size': len(raw)}
    if facts != before or rb._hash(source) != before:
        raise ValueError('MO2 startup input changed during passive evidence capture: ' + source.name)
    directory = rb._safe(Path(session.dir) / 'evidence/root-builder-passive')
    directory.mkdir(parents=True, exist_ok=True)
    artifact = rb._safe(directory / name)
    with artifact.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    if rb._hash(artifact) != facts:
        raise ValueError('Passive startup evidence does not match captured bytes: ' + source.name)
    return {'path': str(artifact), **facts}


def _ini_evidence(session, stage):
    evidence = _evidence(session, session.state['configuration']['mo2_ini'], stage + '.ini')
    session.state['rootBuilderPassive'].setdefault('iniEvidence', {})[stage] = evidence
    session.save()
    return evidence


def _installed_mod_dirs(root):
    """Identify ordinary direct mod directories without reading their contents."""
    anchor = rb._safe(Path(root))
    before = anchor.stat()
    if not stat.S_ISDIR(before.st_mode) or not before.st_ino:
        raise ValueError('Passive copied profile requires an ordinary physical mods directory')
    dirs, folded = {}, set()
    for index, path in enumerate(anchor.iterdir()):
        if index >= 20000:
            raise ValueError('Passive installed mod inventory exceeds its bound')
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            continue
        key = path.name.casefold()
        if key in folded or not info.st_ino:
            raise ValueError('Ambiguous passive installed mod directory')
        folded.add(key)
        dirs[path.name] = [info.st_dev, info.st_ino]
    after = rb._safe(anchor).stat()
    if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
        raise ValueError('Passive installed mods directory changed during inspection')
    return {'path': str(anchor), 'identity': [before.st_dev, before.st_ino], 'directories': dirs}


def _registered_disabled_mods(before, after, installed, *, official=()):
    """Find disabled registrations while requiring all original raw lines in order."""
    if before == after:
        return []
    if before.startswith(b'\xef\xbb\xbf') != after.startswith(b'\xef\xbb\xbf'):
        raise ValueError('Copied profile changed its encoding marker during MO2 startup')
    old, new = (_rows(data, mods=True) for data in (before, after))
    old_names = {name.casefold() for _, _, name in old if name is not None}
    retained, additions = [], []
    for line, marker, name in new:
        if name is None or name.casefold() in old_names:
            retained.append(line)
        elif marker == '-' and name in installed and not name.casefold().endswith('_separator'):
            additions.append(name)
        elif marker == '*' and name in official:
            continue
        elif marker == '*':
            raise ValueError('Copied profile contains an unproved unmanaged registration after MO2 startup')
        else:
            raise ValueError('Copied profile contains an unproved disabled registration after MO2 startup')
    if retained != [line for line, _, _ in old] or not (additions or official):
        raise ValueError('Copied profile changed an original modlist row after MO2 startup')
    return additions


def _copied_order_pins(profile):
    pins = {}
    for name in FILES[1:]:
        path = rb._safe(profile / name)
        try:
            path.lstat()
        except FileNotFoundError:
            pins[name] = None
        else:
            pins[name] = rb._hash(path)
    return pins


def _plugin_order_pins(profile):
    try:
        pins = _copied_order_pins(profile)
    except (OSError, rb.RootBuilderError):
        return None
    return pins if all(pins.values()) else None


def _retained_order_file(entry, expected):
    path = rb._safe(Path(entry['path']))
    with path.open('rb') as stream:
        data = stream.read(expected['size'] + 1)
    actual = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    if actual != expected or actual != {key: entry[key] for key in actual}:
        raise ValueError('Copied profile order evidence differs from its original file pin')
    return data


def _verify_official_boot(contract):
    paths = contract['paths']
    if se_official_profile.snapshot(paths['game'], paths['mo2']) != contract['officialContent']:
        raise ValueError('Physical official Skyrim content changed across MO2 startup')
    if _plugin_order_pins(Path(contract['profile'])) != contract['sourcePluginOrder']:
        raise ValueError('Source profile plugins.txt or loadorder.txt changed after MO2 startup')
    if rb._hash(Path(contract['profile']) / 'modlist.txt')['sha256'] != contract['profileModlistSha256']:
        raise ValueError('Official Skyrim registration needs intact source profile and copied plugin order files')


def _verify_order_serialization(proof, order, report, names, review):
    for name in names:
        review['verification'] = 'rejected-plugin-order-drift'
        expected = proof['profilePluginOrder'][name]
        if expected is None or order[name] is None:
            raise ValueError('Copied profile plugins.txt or loadorder.txt changed presence after MO2 startup: ' + name)
        review['verification'] = 'rejected-profile-evidence'
        original = proof.get('profilePluginEvidence', {}).get(name)
        current = report['files'].get(name)
        if original is None or current is None:
            raise ValueError('Could not retain post-boot copied profile plugin order evidence')
        before = _retained_order_file(original, expected)
        after = _retained_order_file(current, order[name])
        review['verification'] = 'rejected-plugin-order-drift'
        se_official_profile.require_equivalent_order(before, after)


def _describe_modlist_change(before, after):
    old, new = (_rows(data, mods=True) for data in (before, after))
    names = {name.casefold() for _, _, name in old if name is not None}
    retained, added = [], []
    for line, marker, name in new:
        if name is None or name.casefold() in names:
            retained.append(line)
        else:
            added.append((marker, name))
    return {'exactAppendBytes': len(after) - len(before) if after.startswith(before) else None,
            'originalRowsUnchanged': retained == [line for line, _, _ in old],
            'addedRowCount': len(added), 'addedUnmanagedRowCount': sum(marker == '*' for marker, _ in added),
            'addedRows': [{'marker': marker, 'name': name[:256]} for marker, name in added[:16]]}


def _retain_post_boot_profile(session, record, proof, profile, post_boot, order):
    absent = [name for name in FILES[1:] if order is not None and order[name] is None]
    report = {'coldModlistSha256': proof['profileModlistSha256'], 'postBootModlistSha256': post_boot,
              'coldPluginOrder': proof.get('profilePluginOrder'), 'postBootPluginOrder': order,
              'absentFiles': absent, 'files': {}, 'errors': {}}
    record['postBootProfileChange'] = report
    for name in FILES:
        if name in absent:
            continue
        try:
            artifact = _evidence(session, profile / name, 'post-boot.' + name)
            report['files'][name] = artifact
            pin = order.get(name) if order is not None else None
            if pin is not None and {key: artifact[key] for key in pin} != pin:
                raise ValueError('Post-boot order evidence differs from the observed pin: ' + name)
        except (OSError, ValueError) as error:
            report['errors'][name] = str(error)
    original, current = proof.get('profileModlist'), report['files'].get('modlist.txt')
    if original and current:
        try:
            before = rb._safe(Path(original['path'])).read_bytes()
            after = rb._safe(Path(current['path'])).read_bytes()
            if (hashlib.sha256(before).hexdigest() != report['coldModlistSha256']
                    or hashlib.sha256(after).hexdigest() != post_boot or current['sha256'] != post_boot):
                raise ValueError('Post-boot modlist diagnostics need matching cold and post-boot bytes')
            report['modlistDelta'] = _describe_modlist_change(before, after)
        except (OSError, ValueError) as error:
            report['errors']['modlistDelta'] = str(error)
    session.save()
    return current


def _no_root(value, profile):
    enabled = [line[1:] for line in (Path(profile) / 'modlist.txt').read_text(encoding='utf-8-sig').splitlines() if line.startswith('+')]
    if len(enabled) != len(set(enabled)):
        raise ValueError('Ambiguous duplicate enabled mod')
    for name in enabled:
        if Path(name).name != name or name in ('.', '..'):
            raise ValueError('Enabled mod escapes source directory')
        root = rb._safe(Path(value['mods']) / name / 'Root')
        if root.exists():
            raise ValueError('Passive mode forbids enabled Root mod: ' + name)
    overwrite = rb._safe(Path(value['overwrite']) / 'Root')
    if overwrite.exists() and any(overwrite.iterdir()):
        raise ValueError('Passive mode forbids nonempty overwrite Root')
    for item in value.get('staged_plugins', []):
        if item['destination'].replace('\\', '/').split('/', 1)[0].casefold() == 'root':
            raise ValueError('Passive mode forbids staged Root files')


def _inventory(value, policy):
    data = rb._tree(Path(value['mo2']) / 'plugins/data/RootBuilder')
    if not data['exists'] or any(Path(name).name.casefold() == 'builddata.json' for name in data['files']):
        raise ValueError('Passive mode requires existing data and no active BuildData anywhere')
    if rb._digest(data) != policy['dataTreeSha256']:
        raise ValueError('Pinned Root Builder data tree changed')
    game = static_game_tree(value['game'])
    mutable = {name.casefold() for name in policy['mutableGameFiles']}
    for name in list(game['files']):
        if name.casefold() in mutable:
            if name in game['immutableFiles']:
                raise ValueError('Mutable log cannot be hard linked')
            del game['files'][name]
    return data, game


def static_game_tree(anchor):
    """Non-Data root inventory includes hidden names; no VR plugin exclusions."""
    anchor = rb._safe(Path(anchor))
    result = {'path': str(anchor), 'exists': anchor.exists(), 'files': {}, 'directories': [], 'immutableFiles': {}}
    if not anchor.is_dir():
        raise ValueError('Passive static game directory unavailable')
    pending, seen, total = [(anchor, '')], set(), 0
    while pending:
        directory, relative = pending.pop()
        result['directories'].append(relative)
        for path in sorted(directory.iterdir(), key=lambda entry: entry.name.casefold()):
            rb._safe(path)
            if not relative and path.name.casefold() in {'data', 'data files'}:
                continue
            name = relative + '/' + path.name if relative else path.name
            if name.casefold() in seen:
                raise ValueError('Case-ambiguous passive static root path')
            seen.add(name.casefold())
            if path.is_dir():
                pending.append((path, name))
            elif path.is_file():
                facts = rb._hash(path, readonly_hardlink=True)
                result['files'][name] = facts
                total += facts['size']
                stat = path.stat()
                if stat.st_nlink != 1:
                    result['immutableFiles'][name] = {'device': stat.st_dev, 'inode': stat.st_ino,
                                                     'links': stat.st_nlink, **facts}
            else:
                raise ValueError('Special passive static root member')
            if len(seen) > 20000 or total > 2 * 1024 * 1024 * 1024:
                raise ValueError('Passive static root inventory exceeds its bound')
    result['directories'].sort()
    return result


def cold_idle():
    processes = native.processes()
    if type(processes) is not list or not processes:
        raise ValueError('Native process inventory unavailable; cold absence is not proven')
    if any(row['name'].lower() in PROCESS_NAMES for row in processes):
        raise ValueError('Passive Root Builder requires no existing MO2/game/VR process')


def guard_snapshot_target(value, path):
    """No writable snapshot target may alias static roots or another file."""
    path = rb._safe(Path(path))
    if path.exists():
        rb._hash(path)
    game = Path(value['game']).resolve()
    if path.is_relative_to(game):
        relative = path.relative_to(game)
        mutable = {name.casefold() for name in value['root_builder_passive']['mutableGameFiles']}
        if relative.parts[0].casefold() not in {'data', 'data files'} and relative.as_posix().casefold() not in mutable:
            raise ValueError('Static game root cannot be a writable snapshot target')
    return path


def _generic_write_targets(value):
    targets = [Path(value['mo2_ini']), *(Path(path) for path in value.get('extra_files', []))]
    overwrite = Path(value['overwrite'])
    for item in value.get('staged_plugins', []):
        target = overwrite / rb._relative(item['destination'])
        if not target.resolve().is_relative_to(overwrite.resolve()):
            raise ValueError('Staged target escapes overwrite')
        if any(target.resolve().is_relative_to((Path(value['mo2']) / root).resolve())
               for root in ('plugins/data/RootBuilder', 'plugins/rootbuilder')):
            raise ValueError('Staged target overlaps protected Root Builder state')
        targets.append(target)
    return targets


def preflight(value, profile, *, require_idle=True):
    policy = configuration(value.get('root_builder_passive'))
    if (value.get('game_edition') != 'se' or value.get('root_builder') or value.get('root_builder_data') or
            value.get('reuse_test_profile')):
        raise ValueError('Passive Root Builder is separate cold-owned SE-only policy')
    mo2 = rb._safe(Path(value['mo2']))
    ini = rb._safe(Path(value['mo2_ini']))
    portable = rb._safe(mo2 / 'portable.txt')
    if ini != mo2 / 'ModOrganizer.ini' or Path(value['mo2_exe']) != mo2 / 'ModOrganizer.exe' or not portable.is_file():
        raise ValueError('Cold native-INI proof requires this exact portable MO2 instance')
    if rb._hash(Path(value['mo2_exe']))['sha256'] != policy['mo2ExeSha256']:
        raise ValueError('Native portable MO2 executable differs from the pinned settings implementation')
    if require_idle:
        cold_idle()
    plugin = mo2 / 'plugins/rootbuilder'
    if rb.plugin_fingerprint(plugin) != policy['pluginTreeSha256']:
        raise ValueError('Installed passive Root Builder package changed')
    _ini(ini)
    _no_root(value, profile)
    loader = rb._safe(Path(value['game']) / 'skse64_loader.exe')
    if rb._hash(loader)['sha256'] != policy['loaderSha256']:
        raise ValueError('Physical SE SKSE loader absent/changed; passive mode cannot deploy it')
    from .editions import validate_mo2_loader
    loader_contract = validate_mo2_loader(ini.read_text(encoding='utf-8-sig'), value)
    extra = {str(Path(path).resolve()).casefold() for path in value.get('extra_files', [])}
    for name in policy['mutableGameFiles']:
        if str((Path(value['game']) / name).resolve()).casefold() not in extra:
            raise ValueError('Every declared mutable game log must use ordinary extra_files snapshots')
    for path in value.get('extra_files', []):
        path = Path(path).resolve()
        if path.is_relative_to((mo2 / 'plugins/data/RootBuilder').resolve()) or path.is_relative_to(plugin.resolve()):
            raise ValueError('Passive Root Builder inventories own their protected snapshots; no generic extra_files there')
        if path.is_relative_to(Path(value['game']).resolve()):
            relative = path.relative_to(Path(value['game']).resolve())
            if relative.parts[0].casefold() not in {'data', 'data files'} and relative.as_posix().casefold() not in {name.casefold() for name in policy['mutableGameFiles']}:
                raise ValueError('Static game root cannot enter generic extra_files restoration in passive mode')
    data, game = _inventory(value, policy)
    for path in _generic_write_targets(value):
        guard_snapshot_target(value, path)
    contract = {'schemaVersion': 1, 'policy': policy,
                'paths': {key: value[key] for key in ('mo2', 'mo2_ini', 'mo2_exe', 'mods', 'overwrite', 'game')},
                'profile': str(Path(profile)), 'profileModlistSha256': rb._hash(Path(profile) / 'modlist.txt')['sha256'],
                'iniPreimage': rb._hash(ini), 'loaderContract': loader_contract,
                'portablePin': rb._hash(portable), 'data': data, 'game': game}
    if policy.get('officialContent'):
        order = _plugin_order_pins(Path(profile))
        if order is None:
            raise ValueError('Official Skyrim registration needs pinned source plugin order files')
        contract.update(officialContent=se_official_profile.snapshot(value['game'], mo2), sourcePluginOrder=order)
    return contract


def before_setup_writes(session, contract):
    if session.state.get('rootBuilderPassive') or session.state.get('borrowedMO2'):
        raise ValueError('Passive write barrier already registered or session is borrowed')
    if preflight(session.state['configuration'], contract['profile']) != contract:
        raise ValueError('Passive policy or write-target identity changed before setup writes')
    session.state['rootBuilderPassive'] = {'runId': session.state['id'], 'contract': copy.deepcopy(contract),
        'contractSha256': rb._digest(contract), 'phase': 'write-barrier', 'snapshotPaths': []}
    session.state['rootBuilderPassiveWriteBarrier'] = {'contractSha256': rb._digest(contract)}
    session.save()


def _record(session):
    record = session.state.get('rootBuilderPassive')
    if (type(record) is not dict or record.get('runId') != session.state.get('id') or
            record.get('contractSha256') != rb._digest(record.get('contract'))):
        raise ValueError('Passive Root Builder journal/run identity changed')
    return record, record['contract']


def prepare(session, contract):
    if session.state.get('borrowedMO2'):
        raise ValueError('Passive preparation requires a new cold-owned session')
    existing = session.state.get('rootBuilderPassive')
    if existing:
        unused, recorded = _record(session)
        if existing.get('phase') != 'write-barrier' or recorded != contract:
            raise ValueError('Passive preparation intent already consumed or changed')
    cold_idle()
    value = session.state['configuration']
    if preflight(value, contract['profile']) != contract:
        raise ValueError('Passive preflight identity drift before preparation')
    ini = Path(contract['paths']['mo2_ini'])
    snapshots = [row for row in session.state['snapshots'] if Path(row['path']) == ini]
    if len(snapshots) != 1 or snapshots[0].get('sha256') != contract['iniPreimage']['sha256']:
        raise ValueError('Ordinary durable original MO2 INI snapshot required before passive staging')
    record = existing or {'runId': session.state['id'], 'contract': copy.deepcopy(contract), 'contractSha256': rb._digest(contract),
                          'snapshotPaths': []}
    record['phase'] = 'intent'
    session.state['rootBuilderPassive'] = record
    session.save()
    for name in sorted(contract['data']['files']):
        path = Path(contract['data']['path']) / name
        session.snapshot(path)
        record['snapshotPaths'].append(str(path.resolve()))
        session.save()
    session.write(ini, stage_text(ini.read_text(encoding='utf-8-sig')))
    _off(ini)
    record.update(phase='prepared', stagedIniSha256=rb._hash(ini)['sha256'])
    session.save()


def _unchanged(session, contract):
    value = session.state['configuration']
    if rb.plugin_fingerprint(Path(value['mo2']) / 'plugins/rootbuilder') != contract['policy']['pluginTreeSha256']:
        raise rb.RootBuilderUncertainty('Passive Root Builder package drift')
    if rb._hash(value['mo2_exe'])['sha256'] != contract['policy']['mo2ExeSha256']:
        raise rb.RootBuilderUncertainty('Passive native MO2 executable drift')
    data, game = _inventory(value, contract['policy'])
    if data != contract['data'] or game != contract['game']:
        raise rb.RootBuilderUncertainty('Passive Root Builder data/static game-root drift; no automatic root repair')
    if rb._hash(Path(value['mo2']) / 'portable.txt') != contract['portablePin']:
        raise rb.RootBuilderUncertainty('Portable MO2 identity changed')


def before_launch(session):
    record, contract = _record(session)
    cold_idle()
    _unchanged(session, contract)
    _no_root(session.state['configuration'], session.state['testProfile'])
    if record['phase'] != 'prepared':
        raise ValueError('Passive cold-start proof already consumed')
    evidence = _ini_evidence(session, 'cold-staged')
    settings = _off(evidence['path'])
    from .editions import validate_mo2_loader
    loader = validate_mo2_loader(Path(evidence['path']).read_text(encoding='utf-8-sig'), session.state['configuration'])
    if loader != contract['loaderContract']:
        raise ValueError('Registered SE SKSE loader changed before cold MO2 startup')
    profile = Path(session.state['testProfile'])
    modlist = _evidence(session, profile / 'modlist.txt', 'cold-staged.modlist.txt')
    plugin_order = _copied_order_pins(profile)
    order_evidence = {name: _evidence(session, profile / name, 'cold-staged.' + name)
                      for name, pin in plugin_order.items() if pin is not None}
    for name, artifact in order_evidence.items():
        _retained_order_file(artifact, plugin_order[name])
    if 'officialContent' in contract:
        paths = contract['paths']
        if (not all(plugin_order.values())
                or se_official_profile.snapshot(paths['game'], paths['mo2']) != contract['officialContent']
                or _plugin_order_pins(Path(contract['profile'])) != contract['sourcePluginOrder']):
            raise ValueError('Official Skyrim content or plugin order drifted before cold MO2 startup')
    try:
        installed = _installed_mod_dirs(session.state['configuration']['mods'])
    except (OSError, ValueError):
        installed = None  # Exact-byte startup can proceed without an exception proof.
    record.update(phase='cold-start-proof', coldStartProof={'iniSha256': evidence['sha256'],
                  'rootBuilderSettings': settings, 'loaderContract': loader,
                  'profileModlistSha256': modlist['sha256'], 'profileModlist': modlist,
                  'profilePluginOrder': plugin_order, 'profilePluginEvidence': order_evidence,
                  'installedModDirs': installed,
                  'minimumProcessBirth': 116444736000000000 + time.time_ns() // 100, 'method': PROOF})
    session.save()


def verify_boot(session, bridge):
    record, contract = _record(session)
    proof = record.get('coldStartProof', {})
    owned = [row['identity'] for row in session.state.get('owned', []) if row.get('role') == 'mo2']
    if (record['phase'] != 'cold-start-proof' or len(owned) != 1 or native.identity(owned[0]['pid']) != owned[0] or
            Path(owned[0]['path']) != Path(contract['paths']['mo2_exe']) or type(owned[0]['birth']) is not int or owned[0]['birth'] < proof['minimumProcessBirth'] or
            bridge.get('mo2Pid') != owned[0]['pid'] or type(bridge.get('serverBootId')) is not str or not bridge['serverBootId'] or
            type(bridge.get('instanceId')) is not str or not bridge['instanceId'] or
            Path(bridge.get('profilesPath', '')) != Path(session.state['configuration']['profiles'])):
        raise ValueError('Passive proof needs exact newly cold-started owned portable MO2 Bridge instance')
    evidence = _ini_evidence(session, 'post-boot')
    settings = _off(evidence['path'])
    if settings != proof['rootBuilderSettings']:
        raise ValueError('Cold-staged local RootBuilder settings changed before SKSE launch')
    from .editions import validate_mo2_loader
    loader = validate_mo2_loader(Path(evidence['path']).read_text(encoding='utf-8-sig'), session.state['configuration'])
    if loader != proof['loaderContract'] or loader != contract['loaderContract']:
        raise ValueError('Registered SE SKSE loader changed after MO2 startup')
    _unchanged(session, contract)
    modlist = Path(session.state['testProfile']) / 'modlist.txt'
    try:
        profile_evidence = _verify_copied_profile(session, record, contract, proof, modlist)
    except (OSError, ValueError):
        session.save()
        raise
    record.update(phase='verified-before-game', effectiveSettingsProof={**proof, 'mo2': owned[0], 'bridge': copy.deepcopy(bridge),
                  'postBootIniSha256': evidence['sha256'], 'unrelatedIniSerializationChanged': evidence['sha256'] != proof['iniSha256'],
                  **profile_evidence,
                  'basis': 'Pinned portable native MO2 INI existed before process birth; local RootBuilder settings and registered SE loader unchanged after exact owned Bridge boot; copied profile modlist and plugin order verified; audited plugin reads organizer.pluginSetting'})
    session.save()


def _verify_copied_profile(session, record, contract, proof, modlist):
    review = {'verification': 'rejected-profile-evidence', 'coldModlistSha256': proof['profileModlistSha256']}
    record['profileStartup'] = review
    post_boot = rb._hash(modlist)['sha256']
    review['postBootModlistSha256'] = post_boot
    changed = post_boot != proof['profileModlistSha256']
    try:
        order = _copied_order_pins(modlist.parent)
    except (OSError, ValueError):
        review['verification'] = 'rejected-unproved-plugin-order'
        _retain_post_boot_profile(session, record, proof, modlist.parent, post_boot, None)
        raise
    order_pins = proof.get('profilePluginOrder')
    order_proved = isinstance(order_pins, dict) and order_pins.keys() == order.keys()
    changed_order = [name for name in order if order[name] != order_pins[name]] if order_proved else []
    if order_proved:
        review['changedOrderFiles'] = changed_order
    official = contract.get('officialContent')
    after = None
    if changed or changed_order or not order_proved or official is not None:
        after = _retain_post_boot_profile(session, record, proof, modlist.parent, post_boot, order)
    review['verification'] = 'rejected-unproved-plugin-order'
    if not order_proved or ((changed or official is not None) and not all(order_pins.values())):
        raise ValueError('Copied profile plugins.txt or loadorder.txt have no complete cold order proof')
    order_to_compare = FILES[1:] if official is not None else changed_order
    if order_to_compare:
        _verify_order_serialization(proof, order, record['postBootProfileChange'], order_to_compare, review)
    result = {'postBootProfileModlistSha256': post_boot, 'postBootProfilePluginOrder': order,
              'registeredDisabledMods': []}
    if official is not None:
        review['verification'] = 'rejected-profile-evidence'
        _verify_official_boot(contract)
        result['registeredOfficialMods'] = []
    if changed:
        review['verification'] = 'rejected-profile-evidence'
        original = proof.get('profileModlist')
        installed = proof.get('installedModDirs')
        if not original or not installed:
            raise ValueError('Copied profile modlist changed after MO2 startup')
        if rb._hash(Path(contract['profile']) / 'modlist.txt')['sha256'] != contract['profileModlistSha256']:
            review['verification'] = 'rejected-source-drift'
            raise ValueError('Source profile modlist changed after MO2 startup')
        if after is None:
            raise ValueError('Could not retain post-boot copied profile modlist evidence')
        before_path = rb._safe(Path(original['path']))
        before_raw, after_raw = before_path.read_bytes(), rb._safe(Path(after['path'])).read_bytes()
        if (hashlib.sha256(before_raw).hexdigest() != proof['profileModlistSha256'] or
                hashlib.sha256(after_raw).hexdigest() != post_boot or after['sha256'] != post_boot
                or _installed_mod_dirs(session.state['configuration']['mods']) != installed):
            raise ValueError('Passive modlist or installed mod directory evidence changed across MO2 startup')
        review['verification'] = 'rejected-modlist-drift'
        official_names = se_official_profile.append_names(before_raw, after_raw, official['rows']) if official else []
        result['registeredDisabledMods'] = _registered_disabled_mods(
            before_raw, after_raw, installed['directories'], official=official_names)
        if official is not None:
            result['registeredOfficialMods'] = official_names
        result['postBootProfileModlist'] = after
    review['verification'] = 'rejected-profile-evidence'
    _no_root(session.state['configuration'], session.state['testProfile'])
    if _copied_order_pins(modlist.parent) != order or rb._hash(modlist)['sha256'] != post_boot:
        raise ValueError('Copied profile files changed during MO2 startup verification')
    if result.get('registeredOfficialMods'):
        review['verification'] = 'accepted-official-registrations'
    elif result['registeredDisabledMods']:
        review['verification'] = 'accepted-disabled-registrations'
    else:
        review['verification'] = 'accepted-profile-serialization' if changed_order else 'unchanged'
    return result


def restore(session):
    record, contract = _record(session)
    cold_idle()
    _unchanged(session, contract)
    if rb._hash(contract['paths']['mo2_ini']) != contract['iniPreimage']:
        raise rb.RootBuilderUncertainty('Ordinary restoration did not restore the original MO2 INI bytes')
    record['phase'] = 'restored-unchanged'
    session.save()


def restore_precheck(session):
    """Reject alias/drift hazards before the generic writer restores even logs."""
    unused, contract = _record(session)
    cold_idle()
    _unchanged(session, contract)
    targets = [Path(contract['paths']['mo2_ini'])]
    targets.extend(Path(contract['paths']['game']) / name for name in contract['policy']['mutableGameFiles'])
    for target in targets:
        rb._safe(target)
        if target.exists():
            # No readonly-hardlink exception: ordinary recovery would write it.
            rb._hash(target)
    protected = {str(Path(path).resolve()).casefold() for path in session.state['rootBuilderPassive']['snapshotPaths']}
    for snapshot in session.state.get('snapshots', []):
        if str(Path(snapshot['path']).resolve()).casefold() not in protected:
            guard_snapshot_target(session.state['configuration'], snapshot['path'])
