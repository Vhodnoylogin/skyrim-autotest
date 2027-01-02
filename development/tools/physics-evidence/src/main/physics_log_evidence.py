"""Summarize recorded plugin observations or keep solver logs as separate, weaker evidence."""
import argparse
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re

_UPDATE = re.compile(r'(.+?) - (Male|Female) - Thing\.update\(\) (.+?) - Diff: (\S+) (\S+) (\S+) - Collision: (yes|no) - CheckCount: (\d+)')
_SENT = re.compile(r'Sending cbpc event for node:(.+?) actor:(?:0x)?([0-9A-Fa-f]{1,8})')
_BIND = re.compile(r'ConfigMap\[(.+)\] = (\S+) =')
_VALUE = re.compile(r'config\[([^]]+)\]\[([^]]+)\] = (.+)')
_PAIR = re.compile(r'\[([^]]+)\] \[I\] OK: constraint between object (.+?) <-> (.+)')


def observation(text, provider):
    if provider == 'fsmp':
        if m := _PAIR.fullmatch(text):
            return dict(kind='constraint-created', logTime=m[1], nodes=[m[2], m[3]])
        return
    if (m := _SENT.fullmatch(text)) and int(m[2], 16):
        return dict(kind='event-sent', node=m[1], actorFormId=int(m[2], 16))
    if m := _BIND.fullmatch(text):
        return dict(kind='configuration-binding', node=m[1], group=m[2])
    if m := _VALUE.fullmatch(text):
        return dict(kind='configuration-entry', group=m[1], key=m[2], valueText=m[3])
    if m := _UPDATE.fullmatch(text):
        try:
            diff = list(map(float, m.group(4, 5, 6)))
            count = int(m[8])
        except ValueError:
            return
        if all(map(math.isfinite, diff)):
            return dict(kind='node-update', actorLabel=m[1], sex=m[2], node=m[3],
                        diff=diff, collisionReported=m[7] == 'yes', checkCount=count)


def collect(directory, provider, filename):
    path = directory / filename
    result = dict(provider=provider, source=filename, actorFormId=None, producerFrame=None,
                  contactPairStatus='unavailable', absenceProven=False, rows=[])
    if not path.is_file():
        return dict(result, status='unavailable', reason='missing-log')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for number, raw in enumerate(stream, 1):
            digest.update(raw)
            text = raw.decode('utf-8-sig', 'replace').strip()
            row = observation(text, provider)
            if row:
                result['rows'].append(dict(line=number, **row))
    return dict(result, sha256=digest.hexdigest(),
                status='partial' if result['rows'] else 'unavailable')


_SOLVERS = {'autotest.cbpc': 'cbpc', 'autotest.fsmp': 'fsmp'}


def records(run):
    """Replay archived reads in delivery order. Never open a path supplied by a receipt."""
    templates = {}
    for path in sorted(run.glob('step-*.json')):
        step = json.loads(path.read_bytes())
        if step.get('extension', {}).get('extension') not in _SOLVERS:
            continue
        proof = step['evidence']
        if (source := proof.get('step')) and source['section'] == 'steps':
            templates[source['index']] = (source, proof, step['result']['actor'])
        yield path, step
    log = run / 'steps.jsonl'
    if not log.is_file():
        return
    pending = {}
    with log.open('rb') as stream:
        for number, line in enumerate(stream, 1):
            if b'interactive-extension-returned' not in line and b'interactive-action-result' not in line:
                continue
            item = json.loads(line)
            if item['kind'] == 'interactive-extension-returned' and item['extension']['extension'] in _SOLVERS:
                proof = item['evidence']
                command = proof['interactiveCommandId']
                if not re.fullmatch('[0-9a-f]{32}', command) or command in pending:
                    raise ValueError('Invalid interactive plugin command')
                pending[command] = (item['extension'], proof)
            if item['kind'] != 'interactive-action-result' or item['commandId'] not in pending:
                continue
            command = item['commandId']
            identity, proof = pending.pop(command)
            step = item['result']
            path = Path(f'steps.jsonl:{number}')
            if step.get('outcome') == 'result-recorded':
                ref = step['evidence']
                path = run / 'interactive-results' / (command + '.json')
                if path.resolve() != run.resolve() / 'interactive-results' / path.name:
                    raise ValueError('Unexpected interactive evidence location')
                data = path.read_bytes()
                if (len(data) != ref['bytes'] or hashlib.sha256(data).hexdigest() != ref['sha256']
                        or ref['format'] != 'json' or PureWindowsPath(ref['path']).name != path.name):
                    raise ValueError('Invalid interactive evidence digest or name')
                step = json.loads(data)
            template = templates.get(proof['sourceStep']['index'])
            if (not template or template[0] != proof['sourceStep'] or step['extension'] != identity
                    or step['evidence'] != proof or template[2] != step['result']['actor']
                    or any(proof[k] != template[1][k] for k in ('game', 'worldGeneration', 'manifestSha256'))
                    or step['result']['sample']['sequence'] != proof['provider']['sample']['sequence']):
                raise ValueError('Inconsistent interactive source or actor')
            yield path, step
    if pending:
        raise ValueError('Missing interactive plugin result')


def samples(run, edition):
    """Summarize individual reads, preserving identity boundaries across loads and restarts."""
    seen = {}
    for path, step in records(run):
        key = _SOLVERS[step['extension']['extension']]
        raw, proof = step['result'], step['evidence']
        actor, sample = raw['actor'], raw['sample']
        game = proof['game']
        process = raw['process']
        epoch = raw['lifecycleEpoch']
        pin = proof['manifestSha256']
        if not re.fullmatch('[0-9a-f]{64}', pin):
            raise ValueError('Invalid manifest pin in ' + path.name)
        data = (run / 'test-extensions' / (pin + '.json')).read_bytes()
        export = json.loads(data)['exports']['sample']
        provider = proof['provider']
        if not (hashlib.sha256(data).hexdigest() == pin and proof['runId'] == run.name
                and proof['gameEdition'] == edition and raw['ok'] is True and raw['available'] is True
                and raw['contract'] == 'owned-snapshot-v2' and epoch == sample['lifecycleEpoch']
                and process['identityAvailable'] is True and process['pid'] == game['pid']
                and process['createdFileTime100ns'] == game['birth']
                and raw['provider'] == provider['identifier'] == export['provider'] == 'autotest_' + key
                and raw['providerVersion'] == provider['version'] == export['providerVersion']
                and provider['module']['sha256'] == export['providerModule']['sha256']):
            raise ValueError('Inconsistent observation identity in ' + path.name)
        dependencies = {p['basename']: p['sha256'] for p in export['requiredModules']}
        for phase in ('before', 'after'):
            images = proof['requiredModuleImages'][phase]
            if not all(images[name]['sha256'] == sha for name, sha in dependencies.items()):
                raise ValueError('Inconsistent solver image in ' + path.name)
        obs = raw[key]
        row = dict(file=path.name, provider=key, actor=actor, process=process, lifecycleEpoch=epoch,
                   worldGeneration=proof['worldGeneration'], producerFrame=raw['producerFrame'],
                   observedNs=sample['producerMonotonicNs'], sequence=sample['sequence'],
                   manifestSha256=pin, dependencies=dependencies, status=obs['status'], absenceProven=False)
        if 'interactiveCommandId' in proof:
            row.update(interactiveCommandId=proof['interactiveCommandId'], sourceStep=proof['sourceStep']['index'])
        if key == 'cbpc':
            start = obs.get('windowStartNs')
            row.update(events=[], windowStartNs=start, dropped=obs['dropped'],
                       contention=obs.get('contentionDropsSinceLoad'), signedContacts=None)
            for event in obs['events']:
                if event['senderForm'] != actor['form'] or not start <= event['observedNs'] <= obs['windowEndNs']:
                    raise ValueError('Unbound CBPC event in ' + path.name)
                identity = (game['pid'], game['birth'], epoch, proof['worldGeneration'], pin,
                            actor['form'], actor['runtimeHandle'], start, event['sequence'])
                if identity not in seen:
                    row['events'].append(event)
                elif seen[identity] != event:
                    raise ValueError('Conflicting CBPC event in ' + path.name)
                seen[identity] = event
        else:
            for name in ('step', 'pre', 'post', 'diagnostic', 'bodyCount', 'solverBodyCount', 'skeletonBodyCount',
                         'substeps', 'contactStatus', 'contacts', 'contactsDropped', 'truncated', 'unresolvedBodies',
                         'droppedCallbacks', 'bindingReason'):
                row[name] = obs.get(name)
            for point in row['contacts'] or []:
                if not any(end and end['actor'] == actor['form'] and end['runtimeHandle'] == actor['runtimeHandle']
                           for end in (point['a'], point['b'])):
                    raise ValueError('Unbound FSMP contact in ' + path.name)
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--samples', action='store_true', help='Summarize CBPC and FSMP scenario and live-agent reads')
    args = parser.parse_args()
    run = args.run.resolve(strict=True)
    state = json.loads((run / 'state.json').read_text(encoding='utf-8-sig'))
    if state.get('id') != run.name or not state.get('collectionComplete'):
        parser.error('Use the completed run directory with matching identity')
    edition = state['configuration']['game_edition']
    if args.samples:
        print(json.dumps(dict(run=run.name, edition=edition, reads=list(samples(run, edition))), allow_nan=False))
        return
    print(json.dumps(dict(run=run.name, edition=edition,
                          cbpc=collect(run / 'evidence', 'cbpc', 'CBPC-Collision.log'),
                          fsmp=collect(run / 'evidence', 'fsmp', 'hdtsmp64.log')), allow_nan=False))


if __name__ == '__main__':
    main()
