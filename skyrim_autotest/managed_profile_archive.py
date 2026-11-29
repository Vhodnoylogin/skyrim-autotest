"""Retain and replay the original managed VR copied-profile startup decision."""

import hashlib
import math
import os
from pathlib import Path
import re

from . import root_builder
from .copied_profile import FILES
from .scenarios import json_equal


COLD_EVENT = 'root-builder-profile-cold'
PROFILE_EVENT = 'skse-predispatch-root-builder-profile-verified'
_TARGET_EVENT = 'skse-predispatch-bridge-verified'
_LAUNCH_EVENT = 'mo2-launch'
_LIMIT = 4 * 1024 * 1024
_OPERATION = re.compile(r'autotest-[0-9a-f]{32}\Z')


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _time(value):
    return type(value) in (float, int) and 0 < value < 2**53 and math.isfinite(value)


def document_path(directory, stage, name):
    _require(stage in ('cold', 'post-boot') and name in FILES, 'Unsupported managed profile artifact path')
    return directory / 'evidence' / 'root-builder' / (stage + '.' + name)


def read_documents(directory, stage, sample):
    from .qualification_run import _entries
    from .qualification_steps import _signature

    pins, files = sample['documents'], sample['files']
    _require(type(pins) is dict and type(files) is dict and pins.keys() == files.keys()
             and {'modlist.txt'} <= pins.keys() <= set(FILES), 'Managed profile document inventory is incomplete')
    documents = {}
    for name, pin in pins.items():
        _require(type(pin) is dict and set(pin) == {'sha256', 'size'} and type(pin['size']) is int
                 and 0 <= pin['size'] <= _LIMIT and pin['sha256'] == files[name],
                 'Managed profile document pin differs from the live observation')
        path = document_path(directory, stage, name)
        info = _entries(path)
        _require(info.st_size == pin['size'] and info.st_nlink == 1,
                 'Managed profile document size or identity changed')
        stamp = _signature(info)
        with path.open('rb') as stream:
            _require(_signature(os.fstat(stream.fileno())) == stamp,
                     'Managed profile document was replaced before replay')
            raw = stream.read(_LIMIT + 1)
            _require(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == pin['sha256']
                     and _signature(os.fstat(stream.fileno())) == stamp and _signature(path.lstat()) == stamp,
                     'Managed profile document changed during replay')
        documents[name] = raw
    for name in set(FILES) - pins.keys():
        path = document_path(directory, stage, name)
        _require(not path.exists() and not path.is_symlink(), 'Extra managed profile document outside the observation')
    return documents


def _record(state):
    record = state['rootBuilder']
    contract = record['contract']
    _require(record['runId'] == state['id'] and record['contractSha256'] == root_builder._digest(contract),
             'Managed profile evidence differs from its owned Root Builder contract')
    return record, contract


def cold_receipt(state):
    record, _ = _record(state)
    cold = record['coldProfileProof']
    return {'schemaVersion': 1, 'runId': state['id'], 'profile': state['testProfileName'],
            'contractSha256': record['contractSha256'], 'coldProfileSha256': root_builder._digest(cold),
            'observedAt': cold['observedAt']}


def dispatch_receipt(state, target):
    record, _ = _record(state)
    post = record['postBootProfileProof']
    cold = cold_receipt(state)
    _require(post['verification'] == 'accepted' and _time(post.get('observedAt')) and _time(cold.get('observedAt'))
             and _time(target.get('observedAt')) and cold['observedAt'] < target['observedAt'] <= post['observedAt']
             and target['runId'] == cold['runId'] and target['context']['profile'] == cold['profile'],
             'Managed profile evidence does not identify the original accepted predispatch view')
    return {**cold, 'operationId': target['operationId'], 'bridgeTargetSha256': root_builder._digest(target),
            'postBootProfileSha256': root_builder._digest(post), 'observedAt': post['observedAt']}


def _journal(directory, target, cold, proof, state):
    from . import launch_lineage, launch_receipts
    from .qualification_run import _entries
    from .qualification_steps import _artifact, _decode, _JOURNAL_LIMIT, _JSON_LIMIT

    events = (COLD_EVENT, 'mo2-ping', _TARGET_EVENT, PROFILE_EVENT, _LAUNCH_EVENT, 'launch-lineage-recorded')
    path = directory / 'steps.jsonl'
    _entries(path)
    digest, rows, size = hashlib.sha256(), {}, 0
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for number, raw in enumerate(iter(lambda: stream.readline(_JSON_LIMIT + 1), b''), 1):
            size += len(raw)
            _require(len(raw) <= _JSON_LIMIT and size <= _JOURNAL_LIMIT and raw.endswith(b'\n'),
                     'Managed profile journal is incomplete or oversized')
            digest.update(raw)
            row = _decode(raw)
            _require(type(row) is dict and type(row.get('kind')) is str, 'Malformed managed profile journal row')
            kind = row['kind']
            if kind in events:
                _require(kind not in rows and 'scenarioStep' not in row and _time(row.get('at')),
                         'Duplicate, out-of-scope or invalid managed profile journal row')
                rows[kind] = number, row
    _require(tuple(rows) == events and all(left[1]['at'] <= right[1]['at']
             for left, right in zip(rows.values(), tuple(rows.values())[1:])),
             'Original managed profile journal events are missing or out of order')
    for name, expected in ((COLD_EVENT, cold), (_TARGET_EVENT, target), (PROFILE_EVENT, proof)):
        _, original = rows[name]
        _require(original['at'] >= expected['observedAt']
                 and json_equal({key: value for key, value in original.items() if key not in ('kind', 'at')}, expected),
                 'Original managed profile journal proof differs from its retained record')
    _, ping = rows['mo2-ping']
    ping = ping['result']
    _require(ping.get('ok') is True and ping.get('game') == 'SkyrimVR' and ping.get('profile') == cold['profile']
             and launch_lineage._path(ping['modsPath']) == target['context']['modsPath'],
             'Original MO2 ping belongs to a different profile')
    dispatch = state['vrSkseDispatch']
    launch = rows[_LAUNCH_EVENT][1]['result']
    lineage = state['launchLineage']
    key, loader = launch_receipts._loader(launch, dispatch['correlation'], lineage['operation']['operationRecordId'],
                                         launch_lineage._configuration(state))
    recorded = rows['launch-lineage-recorded'][1]
    _require(launch.get('serverBootId') == target['context']['serverBootId']
             and launch.get('op') == 'run' and launch.get('binary') == 'SKSE'
             and key == lineage['key'] == recorded['key'] and launch_lineage._same(loader, lineage['loader'])
             and launch_lineage._same(loader, recorded['loader']) and json_equal(recorded['context'], target['context']),
             'Original managed profile dispatch precedes a different launch or lineage')
    return digest.hexdigest(), {event: rows[event][0] for event in events}


def verify_archive(directory, state):
    """Replay the selected cold-owned VR decision using only archived inputs."""
    from . import launch_lineage

    directory = Path(directory).absolute()
    record, contract = _record(state)
    configuration = state['configuration']
    dispatch = state['vrSkseDispatch']
    binding, target = dispatch['correlation'], dispatch['prelaunchTarget']
    context = target['context']
    proof = dispatch.get('prelaunchManagedProfile')
    cold = cold_receipt(state)
    _require(configuration['game_edition'] == 'vr' and not configuration.get('reuse_test_profile')
             and json_equal(root_builder.configuration(configuration['root_builder']), contract['policy'])
             and cold['profile'] == 'Autotest-' + state['id'] and context['game'] == 'SkyrimVR'
             and context['modsPath'] == launch_lineage._path(contract['paths']['mods'])
             and context['profilesPath'] == launch_lineage._path(contract['paths']['profiles'])
             and binding['callerRunId'] == target['runId'] == state['id']
             and type(binding['operationId']) is str and _OPERATION.fullmatch(binding['operationId'])
             and binding['operationId'] == target['operationId']
             and all(binding[key] == context[key] for key in ('profile', 'serverBootId', 'instanceId'))
             and launch_lineage._same(binding['manager'], target['manager'])
             and target['manager']['pid'] == context['mo2Pid']
             and dispatch.get('prelaunchTargetRequired') is True
             and dispatch.get('outcome') in ('response-observed', 'operation-readback')
             and _time(dispatch.get('at')) and cold['observedAt'] < dispatch['at'] <= target['observedAt']
             and json_equal(proof, dispatch_receipt(state, target)),
             'Original managed profile proof differs from its dispatch, owned profile or contract')
    before, after = record['coldProfileProof'], record['postBootProfileProof']
    cold_documents = read_documents(directory, 'cold', before)
    post_documents = read_documents(directory, 'post-boot', after)
    pins = contract['sourceProfileSha256']
    _require({name: sha for name, sha in before['files'].items() if name != 'modlist.txt'}
             == {name: sha for name, sha in pins.items() if name != 'modlist.txt'}
             and before['normalizedOrder'] == root_builder._order_hashes(
                 {name: root_builder._line_endings(raw) for name, raw in cold_documents.items() if name != 'modlist.txt'}),
             'Cold managed profile order does not reproduce the source plan and original bytes')
    added = root_builder._copied_profile_delta(cold_documents, post_documents, contract['effectiveModlistSha256'],
                                              before['installedModDirs'], after['installedModDirs'])
    _require(added == after['registeredDisabledMods'] and (not added or
             launch_lineage._path(after['installedModDirs']['path']) == context['modsPath']),
             'Original managed profile evidence does not reproduce the accepted disabled-registration list')
    sha, lines = _journal(directory, target, cold, proof, state)
    return {'schemaVersion': 1, 'operationId': proof['operationId'], 'profile': proof['profile'],
            'observedAt': proof['observedAt'], 'coldFiles': before['files'], 'postBootFiles': after['files'],
            'registeredDisabledMods': added, 'journalSha256': sha, 'sourceLines': lines}
