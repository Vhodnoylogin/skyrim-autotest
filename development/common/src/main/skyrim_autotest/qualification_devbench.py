"""Verify the native DevBench release observed before the qualified scenario."""

import hashlib

from .api_contract import MINIMUM_DEVBENCH, require_devbench_release
from .qualification_steps import journal_rows
from .semantic_companion import json_equal


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _original_rows(path):
    expected = (
        'devbench-startup-admitted', 'task-queue-phase', 'inspect-state',
        'devbench-release-admitted', 'task-queue-ready', 'scenario-start',
    )
    rows = {}
    phase = None
    hasher = hashlib.sha256()
    for number, _, row in journal_rows(path, hasher):
        kind = row.get('kind')
        if kind == 'phase':
            phase = row.get('name')
            if phase == 'wait-task-queue':
                kind = 'task-queue-phase'
        elif (phase == 'wait-task-queue' and kind == 'tool' and row.get('tool') == 'inspect'
              and row.get('args') == {'kind': 'state'}):
            kind = 'inspect-state'
        elif kind == 'execution-stage' and row.get('stage', {}).get('name') == 'scenario':
            if row['stage'].get('status') == 'running':
                kind = 'scenario-start'
        if kind == 'devbench-release-refused':
            raise ValueError('Original DevBench release journal contains a refusal')
        if kind not in expected:
            continue
        _require(kind not in rows and 'scenarioStep' not in row,
                 'DevBench release journal has duplicate or scenario-scoped startup evidence')
        rows[kind] = (number, row)
    _require(tuple(rows) == expected, 'Original DevBench release, queue or scenario-start evidence is missing or out of order')
    return rows, hasher.hexdigest()


def verify(directory, state, edition):
    rows, journal_hash = _original_rows(directory / 'steps.jsonl')
    reply = rows['inspect-state'][1]
    sample = reply['result']
    version = require_devbench_release(sample, pid=state['game']['pid'], port=state['port'], edition=edition)
    admission = rows['devbench-release-admitted'][1]
    scenario = rows['scenario-start'][1]
    scenario_stage, = [stage for stage in state['executionStages'] if stage['name'] == 'scenario']
    _require(json_equal(rows['devbench-startup-admitted'][1]['evidence'], state['devbenchStartup'])
             and json_equal(rows['task-queue-ready'][1]['state'], sample)
             and ('port' not in reply or json_equal(reply['port'], state['port']))
             and state['devbenchVersion'] == admission.get('version') == version
             and admission.get('minimumVersion') == MINIMUM_DEVBENCH
             and scenario.get('runId') == state['id']
             and json_equal(scenario['stage']['startedAt'], scenario_stage['startedAt']),
             'DevBench release evidence differs from the owned startup, endpoint or scenario')
    return {'version': version, 'minimumVersion': MINIMUM_DEVBENCH, 'port': state['port'],
            'journalSha256': journal_hash, 'sourceLines': {key: row[0] for key, row in rows.items()}}
