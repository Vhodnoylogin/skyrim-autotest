"""Verify declared SE movement from a retained run without contacting the game."""

import argparse
import json
import ntpath
from pathlib import Path
import re

from . import inventory_events, qualification_modules, qualification_se_motion as witness, qualification_steps, se_motion
from .world_events import WORLD_CHANGES, lifecycle, load_complete, world_changes
from .qualification_run import _archived_source_proof, _entries, _PROOF_ERRORS, _require, _RUN_ID
from .readiness_state import gameplay_ready
from .semantic_companion import json_equal
from .scenarios import validate


_INITIAL = 'initial-world-completed'
_INITIAL_KEY = 'initialWorldTransition'


def _images(state, initial):
    config = state['configuration']
    capability = state['seMotionCapability']
    name = se_motion.DLL.casefold()
    images = {'devbench.dll': capability['devbenchModule'], name: capability['observer']['module']}
    pins = se_motion.staged_pins(config['se_motion'])
    for name, sha in pins.items():
        qualification_modules.require_image(name, sha, images[name])
        destination = ntpath.join('skse', 'plugins', name)
        declared = [row for row in config.get('staged_plugins', ())
                    if ntpath.normcase(ntpath.normpath(row['destination'])) == destination]
        if declared:
            target = ntpath.normcase(ntpath.normpath(ntpath.join(config['overwrite'], destination)))
            staged = [row['sha256'] for row in state.get('stagedPlugins', ())
                      if ntpath.normcase(ntpath.normpath(row['destination'])) == target]
            _require([row['sha256'] for row in declared] == staged == [sha],
                     'SE motion staged image does not match its configuration and admission: ' + name)
    return {'game': initial['afterGame'], 'worldGeneration': initial['worldGeneration'], 'images': images}


def _initial_world(state, scenario, rows):
    line, event = witness._one(rows, lambda row: row['kind'] == _INITIAL, 'initial world completion')
    original = event['transition']
    state_world = state['initialWorldTransition']
    game, generation, cursor = original['afterGame'], original['worldGeneration'], original['cursor']
    start, events = original['cursorBefore'], original['events']
    mode = original['mode']
    fixture = scenario.get('fixture')
    new_game = state['configuration'].get('se_new_game_ui') is True or scenario.get('startMode') == 'new-game'
    expected_mode = 'new-game' if new_game else 'fixture' if fixture else 'cell'
    cell = original['scene']['cell']['formId']

    def expected_lifecycle():
        changes = list(world_changes(events))
        if mode == 'fixture':
            return load_complete(changes)
        return [lifecycle(e) for e in changes] == (['newGame'] if mode == 'new-game' else [])

    _require('scenarioStep' not in event and qualification_modules._valid_game(game)
             and ntpath.basename(game['path']).casefold() == 'skyrimse.exe'
             and json_equal(game, state['game']) and json_equal(game, original['beforeGame'])
             and type(generation) is int and generation == 1 and original['completed'] is True
             and type(start) is int and type(cursor) is int and 0 <= start <= cursor
             and type(events) is list and len(events) == cursor - start
             and all(type(e.get('seq')) is int and e['seq'] == start + i for i, e in enumerate(events, 1))
             and not (new_game and fixture) and mode == expected_mode
             and expected_lifecycle()
             and (mode != 'cell' or any(e.get('topic') == 'scene.cellLoaded'
                                       and e.get('data', {}).get('cell') == original['scene']['cell']['editorId'] for e in events))
             and type(cell) is str and re.fullmatch(r'0x[0-9A-F]{8}', cell) and cell != '0x00000000'
             and gameplay_ready(original['scene'], original['menus'], scenario.get('cell')),
             'Initial SE world lacks a completed native transition to the declared playable cell')
    _require(all(json_equal(value, state_world.get(key)) for key, value in original.items() if key not in ('cursor', 'events'))
             and type(state_world['cursor']) is int and state_world['cursor'] >= cursor
             and json_equal(state_world['events'][:len(events)], events),
             'Archived initial world differs from the original completion')
    return line, original


def _lifecycle_window(rows, initial_line, initial, slots, run_id):
    game, generation = initial['afterGame'], initial['worldGeneration']
    guards = [(line, row) for line, row in rows if row['kind'] == inventory_events.VALIDATED]
    for slot in slots:
        step = slot['proof']
        movement = step['nativeMovement']
        scoped = [(line, row) for line, row in guards
                  if (row.get('scenarioStep') or {}).get('receiptId') == step['receiptId']
                  and row['scenarioStep']['requestAttempt'] == 1]
        before = next((entry for entry in reversed(scoped) if entry[0] < movement['baselineLine']), None)
        after = next((entry for entry in scoped
                      if movement['settledLines'][-1] < entry[0] < step['journal']['returnedLine']), None)
        _require(before is not None and after is not None, 'SE motion lacks original bracketing world guards')
        movement['worldGuards'] = [before[0], after[0]]
    last_guard = slots[-1]['proof']['nativeMovement']['worldGuards'][-1]
    window = [(line, row) for line, row in rows if initial_line < line <= last_guard
              and (row['kind'] != inventory_events.ENVELOPE or row.get('transitionKey') == _INITIAL_KEY)]
    _require(all((row.get('runId') == run_id and row.get('loadOrdinal') is None and row.get('restartOrdinal') is None)
                 if row['kind'] == inventory_events.ENVELOPE else
                 str(row.get('basis')).startswith(_INITIAL_KEY + ' and contiguous native lifecycle;')
                 for _, row in window), 'SE motion world guards refer to a different run or transition')
    begin = initial_line, {'game': game, 'generation': generation, 'cursor': initial['cursor']}
    start, end, events = inventory_events._window(window, begin, window[-1])
    _require(not any(lifecycle(event) in WORLD_CHANGES or event['topic'] == 'scene.cellLoaded' for event in events),
             'SE motion crossed a load or cell transition after the initial world')
    return {'cursorBefore': start, 'cursorAfter': end, 'lastGuardLine': last_guard}


def verify(directory):
    output = {'schemaVersion': 1, 'scope': 'declared-se-motion', 'status': 'unverified'}
    try:
        directory = Path(directory).absolute()
        _entries(directory, directory=True)
        state, _ = qualification_steps._read_json(directory / 'state.json')
        result, _ = qualification_steps._read_json(directory / 'result.json')
        scenario, scenario_sha = qualification_steps._read_json(directory / 'scenario.json')
        run_id = state['id']
        _require(type(run_id) is str and _RUN_ID.fullmatch(run_id) and result.get('id') == run_id
                 and state.get('done') is True and state.get('gameEdition') == state['configuration'].get('game_edition') == 'se'
                 and scenario_sha == state.get('scenarioHash') and json_equal(scenario, state.get('scenario')),
                 'Archive lacks a final SE state bound to the original scenario')
        output.update(runId=run_id, scenarioSha256=scenario_sha)
        validate(scenario, state.get('configuration'))
        _require(se_motion.planned(scenario, state['configuration']), 'No declared SE movement holds in the archived scenario')
        _require(all(json_equal(state[key], result.get(key)) for key in ('seMotionCapability', 'seMotionAttempts')),
                 'Final result differs from archived SE motion state')
        source = _archived_source_proof(directory, state['executorHashes'], state['gameEdition'])
        slots = qualification_steps._read_receipts(directory, 'steps', scenario['steps'], run_id, state['configuration'])
        selected = [slot for slot in slots if witness.tracks_step(slot)]
        for slot in selected:
            slot['motionRows'] = []
        admissions, lifecycle_rows = [], []
        journal_sha = qualification_steps._read_journal(directory / 'steps.jsonl', slots, se_admissions=admissions,
                                                        motion_lifecycle=lifecycle_rows)
        for slot in selected:
            qualification_steps._verify_journal_result(slot, configuration=state['configuration'])
        initial_line, initial = _initial_world(state, scenario, lifecycle_rows)
        cell = initial['scene']['cell']['formId']
        modules = _images(state, initial)
        admitted = witness.verify_series(selected, state, modules, admissions, cell)
        _require(initial_line < admitted, 'SE motion admission precedes initial world completion')
        window = _lifecycle_window(lifecycle_rows, initial_line, initial, selected, run_id)
        _require(state['initialWorldTransition']['cursor'] >= window['cursorAfter'],
                 'Final initial-world cursor precedes the last motion guard')
        proofs = [slot['proof'] for slot in selected]
        total = sum(p['nativeMovement']['sampledMovement']['sampledMovementNs'] for p in proofs)
        output.update(status='verified', executorSource=source, journalSha256=journal_sha, cell=initial['scene']['cell'],
                      game=modules['game'], worldGeneration=modules['worldGeneration'], images=modules['images'],
                      admissionLine=admitted, lifecycle=window, holds=proofs, sampledMovementNs=total,
                      continuousMovementProven=False)
    except _PROOF_ERRORS as error:
        output['reason'] = str(error)
    return output


def main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-motion')
    parser.add_argument('--run-directory', required=True, type=Path)
    options = parser.parse_args(args)
    output = verify(options.run_directory)
    print(json.dumps(output, indent=2))
    return 0 if output['status'] == 'verified' else 2
