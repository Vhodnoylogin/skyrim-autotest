"""One idempotent observation or action in a live unpaired agent session."""
import argparse
import json
from pathlib import Path
import sqlite3
import time
from types import SimpleNamespace

from .command_bus import CommandBus, strict_json
from .interactive import _active_owner_hold, _request


def act(directory, event, action, wait):
    state, target, channel, _, _ = _active_owner_hold(directory)
    settings = state['configuration']['interactive_session']
    if 'agentInput' in settings or 'agentInput' in target:
        raise ValueError('Player chat requires a claimed text or voice command and route-action')
    if not isinstance(action, dict) or action.get('operation') != 'tool':
        raise ValueError('Expected one tool action. Use finish-interactive to end the run.')
    text = json.dumps(action, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    _request(text, settings, SimpleNamespace(state=state))
    bus = CommandBus(channel['database'], channel['claimTimeoutSeconds'], initialize=False)
    session, binding, identity = target['sessionId'], target['binding'], target['channelIdentity']
    ack = bus.submit(session, target['sourceId'], state['id'] + '.' + event, 'text', text,
                     expectedBinding=binding, expectedChannel=identity)
    row = ack['command']
    end = time.monotonic() + wait
    while row['state'] in ('received', 'claimed', 'delivered') and time.monotonic() < end:
        time.sleep(min(.1, max(0, end - time.monotonic())))
        row = bus.action_result(session, binding, identity, row['id'])
    return {'commandId': row['id'], 'runId': state['id'], 'duplicate': ack['duplicate'],
            'state': row['state'], 'result': row['result']}


def main(argv):
    parser = argparse.ArgumentParser(prog='skyrim-autotest act', description=__doc__)
    parser.add_argument('--run-directory', required=True, type=Path)
    parser.add_argument('--id', required=True, help='Unique step ID. Reuse only for the exact same request.')
    parser.add_argument('--wait', type=int, default=30, choices=range(121), metavar='0..120')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--inspect', choices=('scene', 'player', 'state', 'mods'))
    group.add_argument('--request', type=Path, help='UTF-8 schemaVersion 1 tool request')
    args = parser.parse_args(argv)
    if not args.id:
        parser.error('A nonempty step ID is required')
    action = (dict(schemaVersion=1, operation='tool', tool='inspect', args=dict(kind=args.inspect), timeoutSeconds=5)
              if args.inspect else strict_json(args.request.read_text(encoding='utf-8-sig')))
    try:
        receipt = act(args.run_directory, args.id, action, args.wait)
    except sqlite3.Error as error:
        raise ValueError('Game channel unavailable. Check the same step ID before continuing.') from error
    print(json.dumps(receipt))
    if receipt['state'] != 'completed':
        return 3
    return 2 if isinstance(receipt['result'], dict) and receipt['result'].get('outcome') == 'rejected' else 0
