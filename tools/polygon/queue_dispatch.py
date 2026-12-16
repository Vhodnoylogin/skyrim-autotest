"""Advance at most one ordinary order under the standing launch policy."""
import json
import sqlite3
import subprocess


def dispatch_standing(polygon):
    with polygon.connect() as con:
        if not polygon.standing_launch_status(con)['enabled']:
            return {'status': 'disabled'}
        candidates = list(polygon.queue_candidates(con, standing_only=True))
    if not candidates:
        return {'status': 'idle'}
    try:
        if not polygon.environment_idle():
            return {'status': 'waiting', 'code': 'game-busy'}
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError) as error:
        return {'status': 'waiting', 'code': 'environment-unverified', 'detail': str(error)}
    waiting = []
    for candidate in candidates:
        identity = candidate['id']
        try:
            polygon.preview_standing_platform(json.loads(candidate['request']))
        except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError) as error:
            waiting.append({'id': identity, 'detail': str(error)})
            continue
        row = polygon.claim(standing_only=True, expected_order=identity,
                            preflight_waiting=tuple(item['id'] for item in waiting))
        if row is None:
            return {'id': identity, 'status': 'waiting', 'code': 'queue-owner'}
        return polygon.execute_claimed(row, standing=True)
    return {'status': 'waiting', 'code': 'preflight', 'waitingCount': len(waiting), 'orders': waiting[:20]}
