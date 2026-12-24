"""Operator-side launch series. Uses the existing Polygon database, never a private queue."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'autotest/src/main'), str(ROOT)]
from tools.source_layout import POLYGON
from skyrim_autotest.launch_attempts import retryable, validate_limit


def read(path):
    return json.loads(Path(path).read_bytes())


def write_new(path, value):
    with path.open('x', encoding='utf8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write('\n')


def pin(path):
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def next_request(original, path, index, prior, packet_pin):
    """Preserve all external inputs, including original deadline and owner evidence."""
    identity = original['id'] + '-retry-' + str(index)
    accounting = {
        'verifiedBy': original['verifiedBy'],
        'cumulativeActualGameStarts': prior['cumulativeActualGameStartsAfter'],
        'reason': 'Continuation of the preceding restored and released startup attempt.',
        'previousPacket': packet_pin,
    }
    if accounting['cumulativeActualGameStarts'] is None:
        accounting.update(accountingStatus='historical_unknown', historyPins=[packet_pin])
    account_path = path.with_name(identity + '-accounting.json')
    write_new(account_path, accounting)
    target = path.with_name(identity + '-request.json')
    write_new(target, dict(original, id=identity, launchAccounting=pin(account_path),
                           cumulativeActualGameStartsBefore=accounting['cumulativeActualGameStarts']))
    return target


def review_terminal(packet, folder):
    """Check the evidence before asking Polygon for its independent atomic review."""
    run = Path(packet['runDirectory'])
    pins = {Path(row['path']).resolve(): row['sha256'] for row in packet['files']}
    state_file, result_file = run/'state.json', run/'result.json'
    worker_file, exit_file = folder/'worker.json', folder/'child-exit.json'
    for file in (state_file, result_file, worker_file, exit_file, folder/'dispatch-intent.json'):
        if pins.get(file.resolve()) != pin(file)['sha256']:
            raise ValueError('Terminal file identity mismatch: ' + file.name)
    state, result = read(state_file), read(result_file)
    child = read(exit_file)
    starts = packet['actualGameStarts']
    if (type(starts) is not int or starts not in (0, 1)
            or state.get('runner') != read(worker_file)['identity']
            or child.get('timeout') or child.get('returncode') != int(packet['executionOutcome'] != 'passed')
            or state.get('done') is not True or state.get('restored') is not True or state.get('restoreErrors')
            or result.get('restored') is not True or result.get('restoreErrors')
            or result.get('result') != packet['executionOutcome']
            or state.get('order', {}).get('id') != 'qualification-' + packet['id']):
        raise ValueError('Run or restoration mismatch for ' + packet['id'])
    if starts == 0 and (state.get('game') is not None or 'vrSkseDispatch' in state
                        or set(state['launchIntents']) - {'mo2', 'vr'}
                        or any(item['role'] not in ('mo2', 'vr') for item in state['owned'])
                        or (folder/'launch-intent.json').exists() or state.get('checks') or result.get('checks')):
        raise ValueError('Unresolved game launch history')
    archive = run/'test-profile'
    archived = {Path(row['path']).resolve(): row['sha256'] for row in packet['profileArchivePins']}
    if (not archived or Path(state['testProfile']).exists()
            or Path(state['profileArchive']).resolve() != archive.resolve()
            or {p.resolve(): pin(p)['sha256'] for p in archive.rglob('*') if p.is_file()} != archived):
        raise ValueError('Profile archive or restoration mismatch')
    return state


def finish_attempt(board, identity, output):
    """Never use pipeline-clear. The dashboard independently checks custody under its lock."""
    packet = board.qualification_collect(identity)
    if (packet.get('kind') != 'tool-qualification-result' or packet.get('id') != identity
            or packet.get('restored') is not True or packet.get('collectionFinished') is not True
            or packet.get('collectionFindings') or not packet.get('runDirectory')):
        raise ValueError('No settled native result for ' + identity)
    reference = json.loads(board.qualification_show(identity)['packet'])
    state = review_terminal(packet, Path(reference['path']).parent)
    review = output/(identity + '-completion.json')
    write_new(review, {
        'schemaVersion': 1, 'kind': 'tool-qualification-release',
        'qualificationId': identity, 'packetSha256': reference['sha256'],
        'verifiedBy': 'Skyrim Autotest automated operator',
        'summary': 'Terminal state, result and collection matched. Require native and archive checks at release.',
        'reviewedExecutionOutcome': packet['executionOutcome'],
        'reviewedActualGameStarts': packet['actualGameStarts'],
        'nativeCompletionReviewed': True, 'collectionReviewed': True,
        'restorationReviewed': True, 'archiveReviewed': True,
    })
    released = board.qualification_release(identity, review)
    if released.get('status') != 'released' or released.get('id') != identity:
        raise ValueError('No exact release receipt for ' + identity)
    return packet, reference, state


def cancel_unused(board, identity, output, reason):
    row = board.qualification_show(identity)
    if row['status'] != 'prepared':
        return
    plan = json.loads(row['request'])
    path = output/(identity + '-unused.json')
    write_new(path, dict(schemaVersion=1, kind='qualification-prepared-abandon-review',
                         qualificationId=identity, noDispatchReviewed=True, zeroStartsReviewed=True,
                         installationSettled=True, verifiedBy='Skyrim Autotest operator',
                         preparedRequestSha256=hashlib.sha256(row['request'].encode()).hexdigest(),
                         reason=reason, ownerAuthorization=plan['ownerAuthorization']))
    board.cancel_unused_series(identity, path)


def execute(board, path, limit=3, *, idle_check):
    validate_limit(limit)
    path = path.resolve()
    original = read(path)
    current = path
    output = path.parent/(path.stem + '-attempts')
    output.mkdir()
    history = []
    for index in range(1, limit + 1):
        if history:
            time.sleep(3)
            if time.time() >= original['deadlineUtc']:
                break
            board.qualification_verify(board.qualification_show(history[-1]['id']))
            current = next_request(original, path, index, packet, reference)
        idle_check()
        registered = board.register_qualification(current, series=True)
        if registered.get('status') != 'prepared' or registered.get('duplicate'):
            raise ValueError('Only a fresh reservation can start')
        identity = registered['id']
        try:
            write_new(output/(identity + '-registration.json'), registered)
            checked = board.qualification_check(identity)
            write_new(output/(identity + '-preflight.json'), checked)
            if checked.get('validated') is not True:
                raise ValueError('Candidate validation failed')
            idle_check()
            board.qualification_run(identity)
        except BaseException:
            cancel_unused(board, identity, output, 'Operator exited before any dispatch')
            raise
        packet, reference, state = finish_attempt(board, identity, output)
        row = dict(id=identity, packet=reference, runDirectory=packet['runDirectory'],
                   executionOutcome=packet['executionOutcome'], starts=packet['actualGameStarts'],
                   restored=True, released=True, retryable=retryable(state))
        write_new(output/(identity + '-result.json'), row)
        history.append(row)
        if not row['retryable']:
            break
    result = dict(attempts=history, actualGameStarts=sum(a['starts'] for a in history),
                  executionOutcome=history[-1]['executionOutcome'], limit=limit,
                  exhausted=len(history) == limit and history[-1]['retryable'])
    write_new(output/'summary.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--dashboard', type=Path, default=POLYGON,
                        help='Operator modules (default: bundled tools/polygon). Does not select a queue.')
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--attempts', type=int, default=3)
    args = parser.parse_args()
    if not (args.dashboard / 'polygon.py').is_file():
        parser.error('Missing Polygon operator modules')
    sys.path.insert(0, str(args.dashboard.resolve()))
    import polygon
    from skyrim_autotest import native
    root = args.root.resolve()
    if not (root / 'local/skyrim-polygon/queue.sqlite3').is_file():
        parser.error('Missing shared Polygon queue. Check --root before submitting.')
    board = polygon.Polygon(root)

    def idle():
        names = {'skyrimse.exe', 'skyrimvr.exe', 'skse64_loader.exe', 'sksevr_loader.exe',
                 'modorganizer.exe', 'vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe'}
        rows = native.processes()
        if not rows or any(row['name'].lower() in names for row in rows):
            raise ValueError('Native stand is busy or unavailable')
    result = execute(board, args.request, args.attempts, idle_check=idle)
    print(json.dumps(result, indent=2))
    return 0 if result['executionOutcome'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
