"""Project the executor's retained Windows process observations into a report."""

import json
from pathlib import PureWindowsPath


def _game_identity(value):
    return (isinstance(value, dict) and set(value) == {'pid', 'birth', 'path'}
            and type(value['pid']) is int and 0 < value['pid'] < 2**32
            and type(value['birth']) is int and 0 < value['birth'] < 2**64
            and isinstance(value['path'], str) and '\0' not in value['path']
            and PureWindowsPath(value['path']).is_absolute()
            and PureWindowsPath(value['path']).name.casefold() in ('skyrimse.exe', 'skyrimvr.exe'))


def _exit_sample(row, game):
    return (isinstance(row, dict) and type(row.get('schemaVersion')) is int and row['schemaVersion'] == 1
            and row.get('status') == 'exited' and row.get('identityVerified') is True
            and row.get('handleRetained') is True and row.get('exitCodeAvailable') is True
            and _game_identity(row.get('identity')) and row['identity'] == game
            and _game_identity(row.get('expectedIdentity')) and row['expectedIdentity'] == game
            and type(row.get('exitCode')) is int and 0 <= row['exitCode'] < 2**32
            and all(isinstance(row.get(key), str) and row[key] for key in ('stage', 'observedAtUtc'))
            and row.get('exitCodeHex') == f'0x{row["exitCode"]:08X}')


def _same(left, right):
    # Python considers True equal to 1, which the typed receipt does not.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def project(run_id, state, result):
    """Corroborate process exit using the two originals, independently of the test verdict."""
    if not any(key in record for record in (state, result)
               for key in ('gameProcessObservations', 'gameTermination')):
        return {'status': 'unobserved', 'reason': 'No retained process evidence recorded'}

    game = state.get('game')
    owned = state.get('owned')
    if (state.get('id') != run_id or result.get('id') != run_id or not _game_identity(game)
            or not isinstance(owned, list) or sum(isinstance(row, dict) and row.get('role') == 'game'
                and _game_identity(row.get('identity')) and row['identity'] == game for row in owned) != 1):
        return {'status': 'exit_unverified', 'reason': 'Original files lack the same run and exact owned Skyrim process'}

    observations = state.get('gameProcessObservations')
    if not isinstance(observations, list) or not _same(observations, result.get('gameProcessObservations')):
        return {'status': 'exit_unverified', 'reason': 'State and result lack matching process observations'}
    samples = [row for row in observations if _exit_sample(row, game)]
    if len({row['exitCode'] for row in samples}) != 1:
        reason = 'Conflicting retained exit codes' if samples else 'No retained exit code for the exact process'
        return {'status': 'exit_unverified', 'reason': reason}

    latest = samples[-1]
    code, hex_code = latest['exitCode'], latest['exitCodeHex']
    status = 'abnormal_exit' if code else 'exit_observed'
    if state.get('forcedGameStop') is True and result.get('forcedGameStop') is True:
        status = 'forced_stop'
    termination = state.get('gameTermination')
    vr = PureWindowsPath(game['path']).name.casefold() == 'skyrimvr.exe'
    if (not code and status == 'exit_observed' and isinstance(termination, dict)
            and _same(termination, result.get('gameTermination')) and termination.get('kind') == 'normal_close'
            and _game_identity(termination.get('game')) and termination['game'] == game
            and termination.get('identityVerified') is True and termination.get('exitCodeAvailable') is True
            and type(termination.get('exitCode')) is int and termination['exitCode'] == code
            and termination.get('exitCodeHex') == hex_code and termination.get('forcedGameStop') is False
            and state.get('forcedGameStop') is not True and result.get('forcedGameStop') is not True
            and termination.get('ownQuitRequest', vr) is True
            and any(row.get('stage') == termination.get('observationStage') and
                    row.get('observedAtUtc') == termination.get('observedAtUtc') for row in samples)):
        status = 'normal_close'
    return {'status': status, 'game': game, 'exitCode': code, 'exitCodeHex': hex_code,
            'observationStage': latest.get('stage'), 'observedAtUtc': latest.get('observedAtUtc')}
