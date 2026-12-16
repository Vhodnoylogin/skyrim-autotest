"""Owner authorization for ordinary new automatic orders in a local Polygon queue."""
import json
import os
from pathlib import Path


def authority_file(root, path):
    root = root / 'owner-authority'
    path = Path(os.path.abspath(path))
    if (root.resolve() != root or not path.is_relative_to(root) or path.resolve() != path
            or not path.is_file() or path.stat().st_size > 65536):
        raise ValueError('Use a bounded direct file under Polygon local owner-authority')
    return path


def set_policy(polygon, path, enabled):
    import polygon as api
    path = authority_file(polygon.local, path)
    approval = api.read(path)
    if (not isinstance(approval, dict) or set(approval) != {'schemaVersion', 'id', 'enabled', 'ownerAuthorization'}
            or type(approval['schemaVersion']) is not int or approval['schemaVersion'] != 1
            or not api.SAFE_ID.fullmatch(api.required_string(approval, 'id'))
            or approval['enabled'] is not enabled):
        raise ValueError('Supply an exact standing launch policy matching the requested action')
    owner = approval['ownerAuthorization']
    if not isinstance(owner, dict) or set(owner) != {'threadId', 'messageId', 'quote', 'path', 'sha256', 'verifiedBy'}:
        raise ValueError('Separate exact ownerAuthorization is required')
    authority_file(polygon.local, path.parent / api.required_string(owner, 'path'))
    api.owner_evidence(approval, path, require_deadline=False)
    canonical = json.dumps(approval, sort_keys=True, ensure_ascii=False)
    with polygon.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        existing = con.execute("SELECT note FROM events WHERE id=? AND status='standing_launch_policy'",
                               (approval['id'],)).fetchone()
        if existing:
            if existing['note'] != canonical:
                raise ValueError('Standing launch policy id is immutable')
            return {**status(polygon, con), 'duplicate': True}
        polygon.event(con, approval['id'], 'standing_launch_policy', canonical)
        return status(polygon, con)


def current(polygon, con):
    import polygon as api
    row = con.execute("SELECT seq,id,note FROM events WHERE status='standing_launch_policy' ORDER BY seq DESC LIMIT 1").fetchone()
    if not row:
        return {'enabled': False, 'status': 'unconfigured', 'policyId': None}
    result = {'enabled': False, 'status': 'disabled', 'policyId': row['id']}
    try:
        approval = json.loads(row['note'])
        if approval['enabled'] is not True:
            return result
        owner = approval['ownerAuthorization']
        evidence = authority_file(polygon.local, owner['path'])
        if api.digest(evidence) != owner['sha256'] or owner['quote'] not in evidence.read_text(encoding='utf-8-sig'):
            raise ValueError('Standing owner evidence changed')
    except (KeyError, TypeError, ValueError, OSError):
        return {**result, 'status': 'evidence-unverified'}
    return {**result, 'enabled': True, 'status': 'enabled', 'activationSequence': row['seq']}


def status(polygon, con=None):
    if con is not None:
        return current(polygon, con)
    with polygon.connect() as connection:
        return current(polygon, connection)


def authorized(con, order, policy):
    if (not policy['enabled'] or order.get('schemaVersion') != 2 or order.get('mode') != 'automatic'
            or order.get('cycle') is not None):
        return False
    # The ordinary exact group and operator-bound paths still need their own
    # release. A grouped or alternate-bound entry cannot borrow standing authority.
    if (con.execute('SELECT order_id FROM session_members WHERE order_id=?', (order['id'],)).fetchone()
            or con.execute('SELECT id FROM operator_platform_bindings WHERE order_id=?', (order['id'],)).fetchone()):
        return False
    # The old pinned producer already writes the first queued event in the same
    # transaction as the order. Event sequence orders both writes across versions.
    row = con.execute("SELECT min(seq) AS seq FROM events WHERE id=? AND status='queued'", (order['id'],)).fetchone()
    return row['seq'] is not None and row['seq'] > policy['activationSequence']


def other_work_has_priority(polygon, con):
    import polygon as api
    if con.execute("SELECT id FROM qualifications WHERE status IN ('prepared','running')").fetchone():
        return True
    approvals = con.execute("""
        SELECT releases.authorization FROM jobs JOIN released_orders USING(id)
        JOIN releases ON releases.id=released_orders.release_id
        WHERE jobs.status='queued' AND jobs.mode='automatic'
          AND jobs.id NOT IN (SELECT order_id FROM operator_platform_bindings)
        UNION ALL
        SELECT cycles.authorization FROM cycle_slots JOIN cycles ON cycles.id=cycle_slots.cycle_id
        WHERE cycle_slots.status='waiting' AND cycles.status='active'
    """)
    for row in approvals:
        try:
            approval = json.loads(row['authorization'])
            # Both routes store normalized absolute owner-evidence paths.
            api.owner_evidence(approval, polygon.local, require_deadline=False)
        except (KeyError, TypeError, ValueError, OSError):
            continue
        return True
    for row in con.execute("SELECT request FROM retry_attempts WHERE status='queued'"):
        try:
            polygon.retry_authority(json.loads(row['request']))
        except (KeyError, TypeError, ValueError, OSError):
            continue
        return True
    return False
