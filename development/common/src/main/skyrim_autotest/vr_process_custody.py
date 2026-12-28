"""Exact SteamVR child custody using the images admitted for this run."""
from __future__ import annotations
import copy
import json
import math
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace

from .storage import sha as digest
from . import process_exit

MODE = 'exact-steamvr-children-v1'
CURRENT_MODE = 'current-steamvr-children-v1'
RETAINED_PARENT = 'same-handle-original-parent-exit'
IMAGES = {
    'vrstartup.exe': ('bin/win64/vrstartup.exe', 'producer'),
    'vrserver.exe': ('bin/win64/vrserver.exe', 'producer'),
    'vrcompositor.exe': ('bin/win64/vrcompositor.exe', 'producer'),
    'vrmonitor.exe': ('bin/win64/vrmonitor.exe', 'producer'),
    'vrdashboard.exe': ('bin/win64/vrdashboard.exe', 'helper'),
    'vrprismhost.exe': ('bin/win64/vrprismhost.exe', 'helper'),
    'vrwebhelper.exe': ('bin/vrwebhelper/win64/vrwebhelper.exe', 'helper'),
    'steamvr_room_setup.exe': ('tools/steamvr_room_setup/win64/steamvr_room_setup.exe', 'startup-scene'),
}


class Refused(RuntimeError):
    def __init__(self, stage, reason, row=None, current=None):
        self.details = {'stage': stage, 'reason': reason, 'row': row, 'identity': current}
        super().__init__('SteamVR custody refused: ' + json.dumps(self.details, sort_keys=True))


class _UncommittedHelperMissing(Refused):
    pass


class _AwaitHelper(Refused):
    """Yield the discovery lock during an already requested monitor shutdown."""


def normalized(path):
    return str(Path(path).resolve()).replace('\\', '/').casefold()


def identity(value):
    if (not isinstance(value, dict) or set(value) != {'pid', 'birth', 'path'} or
            type(value['pid']) is not int or value['pid'] <= 0 or
            type(value['birth']) is not int or value['birth'] <= 0 or
            not isinstance(value['path'], str) or not Path(value['path']).is_absolute()):
        raise Refused('identity', 'Exact PID/birth/absolute image unavailable', current=value)
    return value


def configuration(value, *, require_source=True):
    if value == {'mode': CURRENT_MODE}:
        return dict(value)
    if (not isinstance(value, dict) or set(value) != {'mode', 'moduleSha256', 'runtime', 'images'} or
            value['mode'] != MODE or not isinstance(value['runtime'], str) or
            not Path(value['runtime']).is_absolute() or not isinstance(value['images'], dict) or
            set(value['images']) != set(IMAGES)):
        raise ValueError('Exact SteamVR custody policy and complete fixed image catalogue required')
    hashes = [value['moduleSha256'], *value['images'].values()]
    if any(not isinstance(item, str) or not re.fullmatch('[0-9a-f]{64}', item) for item in hashes):
        raise ValueError('Every custody source/runtime image needs lowercase SHA256')
    if require_source and digest(__file__) != value['moduleSha256']:
        raise ValueError('SteamVR custody module differs from the persisted source pin')
    return copy.deepcopy(value)


def preflight(value, runtime):
    policy = configuration(value)
    runtime = Path(runtime).resolve()
    exact = policy['mode'] == MODE
    if exact and normalized(runtime) != normalized(policy['runtime']):
        raise ValueError('SteamVR custody runtime differs from OpenVR registration')
    images = {}
    for name, (relative, _) in IMAGES.items():
        path = runtime / relative
        if not path.is_file():
            raise ValueError('SteamVR runtime image missing: ' + str(path))
        images[name] = digest(path)
        if exact and images[name] != policy['images'][name]:
            raise ValueError('SteamVR runtime image changed: ' + str(path))
    return {'mode': policy['mode'], 'moduleSha256': digest(__file__), 'runtime': str(runtime),
            'imageSha256': images}


def catalogue(policy):
    return {name: normalized(Path(policy['runtime']) / relative)
            for name, (relative, _) in IMAGES.items()}


def inventory(rows):
    # Native Toolhelp includes this non-process OS sentinel. Keep the exact
    # row in the complete inventory; it never becomes a candidate/identity.
    sentinel = {'pid': 0, 'parent': 0, 'name': '[System Process]'}
    if (not isinstance(rows, list) or any(not isinstance(row, dict) or
            (row != sentinel and (type(row.get('pid')) is not int or row['pid'] <= 0 or
            type(row.get('parent')) is not int or row['parent'] < 0 or
            not isinstance(row.get('name'), str))) for row in rows)):
        raise Refused('inventory', 'Complete process inventory unavailable')
    by_pid = {row['pid']: row for row in rows}
    if len(by_pid) != len(rows):
        raise Refused('inventory', 'Duplicate PID in process inventory')
    return by_pid


def _key(ident):
    ident = identity(ident)
    return ident['pid'], ident['birth'], normalized(ident['path'])


def _retired(session):
    return {_key(row['identity']) for row in session.state.get('vrProcessCustody', {}).get('retired', [])}


def active_owned(session):
    retired = _retired(session)
    return [row for row in session.state.get('owned', [])
            if row['role'] != 'vr' or _key(row['identity']) not in retired]


def active_members(session):
    retired = _retired(session)
    return [row for row in _members(session) if _key(row['identity']) not in retired]


def _track(session, ident):
    # Existing read/synchronize-only telemetry, never identity(None) as an exit oracle.
    captures = getattr(session, '_vr_exit_captures', None)
    if captures is None:
        captures = session._vr_exit_captures = {}
    key = _key(ident)
    if key not in captures:
        captures[key] = process_exit.capture(ident)
    return captures[key]


class GuardianCaptures:
    """Retain independent read-only witnesses before the runner can disappear.

    A later lookup of an absent PID cannot reconstruct an exit. The guardian
    can instead keep its own previously verified live handles. These never
    establish new membership or replace the two inventory/exit checks.
    """
    def __init__(self):
        self._binding = None
        self._handles = {}

    def _members(self, state):
        session = SimpleNamespace(state=state)
        policy = configuration(_policy(session))
        binding = (state['id'], identity(state['runner']), state['launchIntents']['vr'], policy)
        if self._binding is None:
            self._binding = copy.deepcopy(binding)
        if self._binding != binding:
            return {}
        expected = catalogue(policy)
        owned = {row['identity']['pid']: row['identity'] for row in active_owned(session)
                 if row['role'] == 'vr'}
        result = {}
        for member in active_members(session):
            name, ident = member['name'], identity(member['identity'])
            # Do not transfer a launcher's retained-parent admission capability.
            if name == 'vrstartup.exe':
                continue
            if (name not in expected or owned.get(ident['pid']) != ident
                    or normalized(ident['path']) != expected[name]
                    or member['imageSha256'] != policy['images'][name]):
                return {}
            result[_key(ident)] = member
        return result

    def observe(self, state):
        try:
            members = self._members(state)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            members = {}  # Unavailable evidence cannot stop guardian supervision.
        for key, (original, handle) in list(self._handles.items()):
            if members.get(key) != original:
                handle.close()
                del self._handles[key]
        for key, member in members.items():
            if key in self._handles:
                continue
            handle = process_exit.capture(member['identity'])
            proof = handle.snapshot()
            if (proof.get('status') == 'running' and proof.get('identityVerified') is True
                    and proof.get('handleRetained') is True and proof.get('identity') == member['identity']):
                self._handles[key] = (copy.deepcopy(member), handle)
            else:
                handle.close()

    def attach(self, session):
        """Only inside the recovery mutex, after re-reading and binding the run."""
        if not self._handles:
            return 0
        members = self._members(session.state)
        captures = getattr(session, '_vr_exit_captures', {})
        added = 0
        for key, (member, handle) in self._handles.items():
            if members.get(key) != member or key in captures:
                continue
            proof = handle.snapshot()
            if (proof.get('handleRetained') is True and proof.get('identityVerified') is True
                    and proof.get('status') in ('running', 'exited') and proof.get('identity') == member['identity']):
                captures[key] = handle
                added += 1
        session._vr_exit_captures = captures
        return added

    def close(self):
        for _, handle in self._handles.values():
            handle.close()
        self._handles.clear()


def retirement_plan(rows, samples, owned, exit_observations):
    by_pid = inventory(rows); result = []
    for item in owned:
        if item['role'] != 'vr':
            continue
        old = identity(item['identity']); pid = old['pid']; row = by_pid.get(pid); current = samples.get(pid)
        proof = exit_observations.get(_key(old), {})
        exited = proof.get('status') == 'exited' and proof.get('identityVerified') is True and proof.get('identity') == old
        if exited and current in (None, old):
            # A retained Windows handle can keep an exited object queryable by PID.
            # Wait for fresh inventory disappearance; never use it as a live parent.
            if row is not None:
                raise Refused('identity', 'Certified exited process awaits complete inventory disappearance', row)
            result.append({'identity': copy.deepcopy(old), 'reason': 'exact-exit', 'proof': copy.deepcopy(proof)})
            continue
        if current == old:
            if row is None:
                raise Refused('inventory', 'Live owned PID is absent from complete inventory', current=current)
            continue
        if current is None:
            if row is not None:
                raise Refused('identity', 'Process is transient or unidentifiable; no retirement', row)
            proof = exit_observations.get(_key(old), {})
            if not (proof.get('status') == 'exited' and proof.get('identityVerified') is True and proof.get('identity') == old):
                raise Refused('exit', 'Exact owned exit is UNKNOWN; no retirement', current=old)
            result.append({'identity': copy.deepcopy(old), 'reason': 'exact-exit', 'proof': copy.deepcopy(proof)})
            continue
        current = identity(current)
        if row is None:
            raise Refused('inventory', 'Live or reused owned PID is absent from complete inventory', current=current)
        if current['pid'] != pid or current['birth'] <= old['birth'] or Path(current['path']).name.casefold() != row['name'].casefold():
            raise Refused('retirement', 'Replacement identity/inventory is incoherent', row, current)
        if row['name'].casefold() in IMAGES:
            raise Refused('ledger', 'Owned PID was reused by a fresh runtime image', row, current)
        result.append({'identity': copy.deepcopy(old), 'reason': 'pid-reused',
                       'replacement': copy.deepcopy(current), 'row': copy.deepcopy(row)})
    return result


def _same_retirement(first, second):
    """Stable decision identity; refreshed observation timestamps are evidence, not identity."""
    return (first.get('identity') == second.get('identity') and first.get('reason') == second.get('reason')
            and first.get('replacement') == second.get('replacement') and first.get('row') == second.get('row'))


def _observe_retirements(session, rows, samples, native, remaining=None):
    owned = active_owned(session); observations = {}
    captures = getattr(session, '_vr_exit_captures', {})
    used_captures = {}
    for item in owned:
        if item['role'] != 'vr':
            continue
        ident = item['identity']; capture = captures.get(_key(ident))
        if capture is not None:
            used_captures[_key(ident)] = capture
            observations[_key(ident)] = capture.snapshot()
            if ident == _original_root(session) and observations[_key(ident)]['status'] == 'exited':
                observations[_key(ident)]['exactExitFiletime'] = capture.exact_exit_filetime()
        elif samples.get(ident['pid']) == ident:
            used_captures[_key(ident)] = _track(session, ident)
        if remaining:
            remaining()
    planned = retirement_plan(rows, samples, owned, observations)
    if not planned:
        return False
    # A second complete inventory and repeated exact lookup precede durable retirement.
    fresh = native.processes(); inventory(fresh)
    if remaining:
        remaining()
    again = {item['identity']['pid']: copy.deepcopy(native.identity(item['identity']['pid']))
             for item in owned if item['role'] == 'vr'}
    # Processes may end between the first snapshots and this fresh inventory.
    # Refresh ONLY the original retained capture objects, never reopen by PID.
    confirmed_observations = {}
    current_captures = getattr(session, '_vr_exit_captures', {})
    for item in owned:
        if item['role'] != 'vr':
            continue
        ident = item['identity']; capture = used_captures.get(_key(ident))
        if capture is not None:
            if current_captures.get(_key(ident)) is not capture:
                raise Refused('retirement', 'Retained exact exit capture changed before confirmation', current=ident)
            confirmed_observations[_key(ident)] = capture.snapshot()
            if ident == _original_root(session) and confirmed_observations[_key(ident)]['status'] == 'exited':
                confirmed_observations[_key(ident)]['exactExitFiletime'] = capture.exact_exit_filetime()
        if remaining:
            remaining()
    confirmed = retirement_plan(fresh, again, owned, confirmed_observations)
    if remaining:
        remaining()
    commits = []
    for item in planned:
        matches = [value for value in confirmed if _same_retirement(item, value)]
        if len(matches) != 1:
            raise Refused('retirement', 'Exact retirement evidence changed before commit', current=item['identity'])
        record = copy.deepcopy(matches[0])
        record['initialExitObservation'] = copy.deepcopy(observations.get(_key(item['identity']), {}))
        record['confirmationExitObservation'] = copy.deepcopy(confirmed_observations.get(_key(item['identity']), {}))
        commits.append(record)
    with session.lock:
        if remaining:
            remaining()
        state = session.state['vrProcessCustody']
        for item in commits:
            state.setdefault('retired', []).append(copy.deepcopy(item))
        session.save()
        if remaining:
            remaining()
    root = _original_root(session)
    for item in commits:
        ident = item['identity']
        if not (ident == root and item['reason'] == 'exact-exit'):
            capture = captures.pop(_key(ident), None)
            if capture is not None:
                capture.close()
        session.log('vr-exact-identity-retired', retirement=item, replacementNotOwned=True)
    return True


def plan(rows, identities, owned, members, intent, policy, *, original_exit=None):
    """Pure admission plan over one inventory and an immutable identity sample.

    Each new child must reach an exact owned parent. The explicit launcher may
    already have exited if its original retained handle proves the exact lifetime.
    Fixed-point ordering makes the result independent of enumeration order.
    """
    by_pid = inventory(rows)
    if (not isinstance(intent, dict) or type(intent.get('at')) not in (int, float) or
            not math.isfinite(intent['at']) or intent['at'] <= 0):
        raise Refused('intent', 'Finite original owned launch timestamp unavailable')
    expected = catalogue(policy)
    ledger = {item['identity']['pid']: identity(item['identity']) for item in owned if item['role'] == 'vr'}
    certified = {item['identity']['pid']: item for item in members}
    if len(ledger) != sum(item['role'] == 'vr' for item in owned) or len(certified) != len(members):
        raise Refused('ledger', 'Duplicate owned PID or custody certificate')
    for pid, recorded in ledger.items():
        if pid not in by_pid and identities.get(pid) is not None:
            raise Refused('inventory', 'Live or reused owned PID is absent from complete inventory', current=identities[pid])
        if pid in by_pid and by_pid[pid]['name'].casefold() not in IMAGES:
            raise Refused('ledger', 'Owned VR PID now has a different process name', by_pid[pid], identities.get(pid))
    candidates = [row for row in rows if row['name'].casefold() in IMAGES]
    current = {}
    pending, result = [], []
    for row in candidates:
        ident = identities.get(row['pid'])
        if ident is None:
            raise Refused('identity', 'Process is transient or unidentifiable; no adoption', row)
        ident = identity(ident)
        name = row['name'].casefold()
        if ident['pid'] != row['pid'] or normalized(ident['path']) != expected[name]:
            raise Refused('image', 'Known name has a different exact image', row, ident)
        current[ident['pid']] = ident
        if ident['pid'] in ledger:
            if ledger[ident['pid']] != ident or certified.get(ident['pid'], {}).get('identity') != ident:
                raise Refused('ledger', 'Owned PID was reused or lacks this policy custody certificate', row, ident)
            continue
        if ident['pid'] in certified:
            raise Refused('ledger', 'Custody certificate conflicts with owned ledger', row, ident)
        if ident['birth'] / 10_000_000 - 11_644_473_600 < intent['at']:
            raise Refused('birth', 'Process predates the owned VR launch intent', row, ident)
        pending.append(row)
    while pending:
        progress = False
        for row in pending[:]:
            child = current[row['pid']]
            parent = identities.get(row['parent'])
            origin = 'fresh-live-owned-parent'
            if (original_exit is not None and row['parent'] == original_exit[0]['pid'] and
                    row['parent'] not in by_pid):
                root, exit_time = original_exit
                if parent not in (None, root) or not root['birth'] < child['birth'] < exit_time:
                    raise Refused('parent', 'Child is outside the retained launcher lifetime', row, child)
                parent, origin = root, RETAINED_PARENT
            else:
                if parent is None:
                    raise Refused('parent', 'New child has no live identifiable parent', row, child)
                parent = identity(parent)
                if parent['pid'] != row['parent'] or row['parent'] not in by_pid or parent['birth'] > child['birth']:
                    raise Refused('parent', 'Parent born after child: reused PID or incoherent ancestry', row, child)
                anchor = ledger.get(row['parent'])
                if anchor is None:
                    continue
                if parent != anchor:
                    raise Refused('parent', 'Owned parent PID identity changed', row, child)
            item = {'identity': copy.deepcopy(child), 'parent': copy.deepcopy(parent),
                    'name': row['name'].casefold(), 'kind': IMAGES[row['name'].casefold()][1],
                    'origin': origin, 'imageSha256': policy['images'][row['name'].casefold()]}
            result.append(item)
            ledger[child['pid']] = child
            pending.remove(row)
            progress = True
        if not progress:
            row = pending[0]
            raise Refused('parent', 'New VR image has no currently live exact owned ancestry', row, current[row['pid']])
    return result


def _policy(session):
    declared = session.state.get('configuration', {}).get('vr_process_custody')
    if declared != {'mode': CURRENT_MODE}:
        return declared

    snapshot = session.state.get('preflight', {}).get('vrProcessCustody')
    if (not isinstance(snapshot, dict) or set(snapshot) != {'mode', 'moduleSha256', 'runtime', 'imageSha256'}
            or snapshot['mode'] != CURRENT_MODE):
        raise Refused('preflight', 'Original SteamVR image snapshot unavailable')
    try:
        return configuration({'mode': MODE, 'moduleSha256': snapshot['moduleSha256'],
                              'runtime': snapshot['runtime'], 'images': snapshot['imageSha256']},
                             require_source=False)
    except ValueError as error:
        raise Refused('preflight', 'Invalid original SteamVR image snapshot') from error


def verify_startup_image(session, executable):
    """Refuse a changed startup executable before dispatching the native process."""
    policy = _policy(session)
    if (normalized(executable) != catalogue(policy)['vrstartup.exe']
            or digest(executable) != policy['images']['vrstartup.exe']):
        raise Refused('prelaunch', 'SteamVR startup image changed after preflight', current=str(executable))


def _members(session):
    return session.state.get('vrProcessCustody', {}).get('members', [])


def _original_root(session):
    roots = [row['identity'] for row in _members(session)
             if row.get('name') == 'vrstartup.exe' and row.get('origin') == 'original-explicit-spawn']
    return roots[0] if len(roots) == 1 else None


def _original_exit(session):
    root = _original_root(session)
    if root is None:
        return None
    capture = getattr(session, '_vr_exit_captures', {}).get(_key(root))
    value = capture.exact_exit_filetime() if capture is not None else None
    return (root, value) if value is not None else None


def release_original_root(session):
    root = _original_root(session)
    if root is not None:
        capture = getattr(session, '_vr_exit_captures', {}).pop(_key(root), None)
        if capture is not None:
            capture.close()


def _retained_parent_proof(item, session, process_inventory, lookup):
    if process_inventory is None:
        return None
    anchor = _original_exit(session)
    parent, child = item['parent'], item['identity']
    if anchor is None or parent != anchor[0] or not parent['birth'] < child['birth'] < anchor[1]:
        return None
    fresh = inventory(process_inventory())
    row = fresh.get(child['pid'])
    if (fresh.get(parent['pid']) is not None or row is None or row['parent'] != parent['pid'] or
            row['name'].casefold() != item['name'] or lookup(child['pid']) != child or
            lookup(parent['pid']) not in (None, parent) or _original_exit(session) != anchor):
        return None
    return {'parent': parent, 'child': child, 'parentExitFiletime': anchor[1], 'parentPidAtDiscovery': row['parent']}


def _remaining(session, clock, end=None):
    left = session.state.get('deadline', float('nan')) - clock.time()
    if end is not None:
        left = min(left, end - clock.monotonic())
    if not math.isfinite(left) or left <= 0:
        raise Refused('deadline', 'Original phase deadline expired; no process action')
    return left


def _commit_additions(session, additions):
    """Pure staging under the caller's lock; exact duplicates are idempotent only."""
    retired = _retired(session)
    owned = copy.deepcopy(active_owned(session))
    members = copy.deepcopy(active_members(session))
    result = []
    for item in additions:
        ident = identity(item['identity'])
        if _key(ident) in retired or (item.get('parent') and _key(item['parent']) in retired and
                                     item.get('origin') != RETAINED_PARENT):
            raise Refused('commit', 'Retired exact identity cannot regain custody', current=ident)
        prior = [row for row in owned if row['identity']['pid'] == ident['pid']]
        certificates = [row for row in members if row['identity']['pid'] == ident['pid']]
        expected = {'role': 'vr', 'identity': ident}
        if prior or certificates:
            if len(prior) != 1 or len(certificates) != 1 or prior[0] != expected or certificates[0] != item:
                raise Refused('commit', 'Conflicting or orphan exact custody certificate', current=ident)
            continue
        owned.append(copy.deepcopy(expected)); members.append(copy.deepcopy(item))
        result.append(copy.deepcopy(item))
    return result


def _persist(session, additions, lookup, remaining=None, *, process_inventory=None):
    """Never re-look up a PID and accidentally own its replacement."""
    if not additions:
        return
    with session.lock:
        if remaining:
            remaining()
        reviewed, retained_proofs = [], []
        for entry in additions:
            item = copy.deepcopy(entry)
            ident = item['identity']
            current = lookup(ident['pid'])
            if current != ident:
                error_type = Refused
                if (current is None and item['kind'] == 'helper'
                        and not any(row['identity']['pid'] == ident['pid'] for row in active_owned(session))):
                    error_type = _UncommittedHelperMissing
                raise error_type('commit', 'Candidate identity changed before custody commit', current=ident)
            if item['parent'] and (item['origin'] == RETAINED_PARENT or
                                   lookup(item['parent']['pid']) != item['parent']):
                proof = _retained_parent_proof(item, session, process_inventory, lookup)
                if proof is None:
                    raise Refused('commit', 'Live parent identity changed before custody commit', current=item['parent'])
                item['origin'] = RETAINED_PARENT
                retained_proofs.append(proof)
            for ident in (item['identity'], item['parent']):
                if ident is None or Path(ident['path']).name.casefold() not in IMAGES:
                    continue
                if ident == item['parent'] and item['origin'] == RETAINED_PARENT:
                    continue
                proof = _track(session, ident).snapshot()
                if not (proof.get('status') == 'running' and proof.get('identityVerified') is True and proof.get('identity') == ident):
                    if ident == item['parent']:
                        proof = _retained_parent_proof(item, session, process_inventory, lookup)
                        if proof is not None:
                            item['origin'] = RETAINED_PARENT
                            retained_proofs.append(proof)
                            continue
                    raise Refused('commit', 'Exact live exit observer unavailable before custody commit', current=ident)
            reviewed.append(item)
            if remaining:
                remaining()
        # Another caller may have committed the same precomputed plan. Recheck
        # ownership AND the full certificate atomically, not just its PID.
        additions = _commit_additions(session, reviewed)
        if not additions:
            return
        if remaining:
            remaining()
        state = session.state.setdefault('vrProcessCustody', {'mode': MODE, 'members': [], 'shutdownIntents': []})
        for item in additions:
            session.state['owned'].append({'role': 'vr', 'identity': copy.deepcopy(item['identity'])})
            state['members'].append(copy.deepcopy(item))
        if retained_proofs:
            state.setdefault('retainedParentEdges', []).extend(retained_proofs)
        session.save()
        if remaining:
            remaining()
    for item in additions:
        _track(session, item['identity'])
        session.log('vr-child-custody-recorded', member=item)


def seed(session, pid, native):
    """Certify only the original explicit Popen vrstartup, never a discovered seed."""
    policy = _policy(session)
    if not policy:
        return
    ident = identity(native.identity(pid))
    rows = [row for row in native.processes() if row['pid'] == pid]
    runner = identity(session.state['runner'])
    intent = session.state['launchIntents']['vr']
    if (len(rows) != 1 or rows[0]['parent'] != runner['pid'] or native.identity(runner['pid']) != runner or
            ident['birth'] < runner['birth'] or ident['birth'] / 10_000_000 - 11_644_473_600 < intent['at'] or
            normalized(ident['path']) != catalogue(policy)['vrstartup.exe'] or
            digest(ident['path']) != policy['images']['vrstartup.exe']):
        raise Refused('seed', 'Explicit VR startup seed identity/image/parent unavailable', rows, ident)
    item = {'identity': copy.deepcopy(ident), 'parent': runner, 'name': 'vrstartup.exe',
            'kind': 'producer', 'origin': 'original-explicit-spawn', 'imageSha256': policy['images']['vrstartup.exe']}
    _persist(session, [item], native.identity)


def _discovery_budget(session, clock):
    """Capture before waiting; a repeated call in one phase cannot extend clocks."""
    context_wall = session.state.get('deadline', float('nan'))
    wall = context_wall
    phase = session.state.get('phase')
    left = _remaining(session, clock)
    mono = clock.monotonic() + left
    prior = getattr(session, '_vr_discovery_phase_cap', None)
    if prior and prior['phase'] == phase:
        wall = min(wall, prior['wall'])
        mono = min(mono, prior['monotonic'])
    def remaining():
        if session.state.get('phase') != phase or session.state.get('deadline') != context_wall:
            raise Refused('deadline', 'Original custody discovery phase changed while waiting')
        result = min(wall-clock.time(), mono-clock.monotonic())
        if not math.isfinite(result) or result <= 0:
            raise Refused('deadline', 'Original custody discovery deadline expired; no process action')
        return result
    return {'phase': phase, 'wall': wall, 'monotonic': mono, 'contextWall': context_wall}, remaining


class _WaitExpired(Refused):
    pass


def _wait_remaining(cap, clock):
    left = min(cap['wall']-clock.time(), cap['monotonic']-clock.monotonic())
    if not math.isfinite(left) or left <= 0:
        raise _WaitExpired('deadline', 'Original pre-wait custody deadline expired; no process action')
    return left


def discover(session, native, clock=time):
    if not _policy(session) or 'vr' not in session.state.get('launchIntents', {}):
        return native.processes()
    wait_cap, _ = _discovery_budget(session, clock)
    acquired = False
    try:
        while not acquired:
            acquired = session.lock.acquire(timeout=min(.05, _wait_remaining(wait_cap, clock)))
        _wait_remaining(wait_cap, clock)
        # Session.phase may legitimately change while this caller waits. Capture
        # its current context under the lock; this call still retains the OLD
        # wait cap as well as the current phase's earliest original envelope.
        cap, phase_remaining = _discovery_budget(session, clock)
        session._vr_discovery_phase_cap = cap
        def remaining():
            return min(phase_remaining(), _wait_remaining(wait_cap, clock))
        remaining()
        return _discover_locked(session, native, clock, remaining)
    except _WaitExpired:
        changed = (session.state.get('phase') != wait_cap['phase'] or
                   session.state.get('deadline') != wait_cap['contextWall'])
        if changed and getattr(session, 'heartbeat_thread_id', None) == threading.get_ident():
            # Benign skipped heartbeat discovery: ZERO rows prevents the generic
            # runner's following ancestry loop from adopting after an expired
            # old cap. No snapshot/quiescence claim or process action follows.
            return []
        raise
    finally:
        if acquired:
            session.lock.release()


def _vanished_webhelper(session, native, rows, samples, row, policy, remaining, clock, end):
    """Discard an obsolete Toolhelp snapshot, never grant custody from a missing PID."""
    pid, parent = row['pid'], row['parent']
    members = {item['identity']['pid']: item for item in active_members(session)}
    anchor = members.get(parent)
    if (not anchor or anchor['name'] != 'vrwebhelper.exe' or
            any(x['identity']['pid'] == pid for x in session.state['owned']) or
            any(x['identity']['pid'] == pid for x in _members(session)) or
            any(x['parent'] == pid for x in rows)):
        return None
    # All other SteamVR rows must independently pass normal admission. A new
    # sibling, a foreign process or an incomplete ancestry invalidates this retry.
    others = [x for x in rows if x['pid'] != pid]
    if plan(others, samples, active_owned(session), active_members(session),
            session.state['launchIntents']['vr'], policy, original_exit=_original_exit(session)):
        return None
    original = inventory(rows).get(parent)
    ident = anchor['identity']
    if (not original or samples.get(parent) != ident or
            anchor['imageSha256'] != policy['images']['vrwebhelper.exe'] or
            digest(ident['path']) != anchor['imageSha256']):
        return None
    for _ in range(2):
        remaining()
        fresh = native.processes()
        by_pid = inventory(fresh)
        if (pid in by_pid or by_pid.get(parent) != original or any(x['parent'] == pid for x in fresh)
                or native.identity_sample(pid) != (None, 87) or not native.alive(ident)
                or clock.monotonic() >= end):
            return None
        remaining()
    return fresh


def _draining_helper(session, row, known):
    """Only a retained helper after a successfully posted quit can wait longer."""
    if (session.state.get('phase') != 'stop-and-restore' or not known
            or row.get('name', '').casefold() != 'vrwebhelper.exe'):
        return False
    state = session.state['vrProcessCustody']
    if 'shutdownDeadline' not in state or not any(
            intent['outcome'] == 'response-observed' and intent.get('route') == 'normal-monitor-quit-all'
            and intent.get('postAccepted') is True
            and any(member['name'] == 'vrmonitor.exe' and member['identity'] == intent['identity']
                    for member in state['members']) for intent in state['shutdownIntents']):
        return False
    if not any(member['identity'] == known and member['name'] == 'vrwebhelper.exe'
               and member['parent']['pid'] == row['parent'] for member in active_members(session)):
        return False
    capture = getattr(session, '_vr_exit_captures', {}).get(_key(known))
    proof = capture.snapshot() if capture else {}
    return (proof.get('handleRetained') is True and proof.get('identityVerified') is True
            and proof.get('identity') == known and proof.get('status') in ('running', 'exited'))


def _quit_remaining(session, clock):
    cap = session.state['vrProcessCustody']['shutdownDeadline']
    left = min(_remaining(session, clock, cap['monotonic']), cap['wall'] - clock.time())
    if not math.isfinite(left) or left <= 0:
        raise Refused('deadline', 'Original shutdown wall deadline expired; no process action')
    return left


def _discover_locked(session, native, clock, remaining):
    policy = _policy(session)
    remaining()
    rows = native.processes()
    remaining()
    settle_end = clock.monotonic() + min(2, remaining())
    discarded_helpers = {}
    while True:
        try:
            inventory(rows)
            for row in rows:
                if row['pid'] in discarded_helpers or row['parent'] in discarded_helpers:
                    raise Refused('commit', 'Discarded helper PID reappeared during custody discovery',
                                  row, discarded_helpers.get(row['pid'], discarded_helpers.get(row['parent'])))
            needed = {pid for row in rows if row['name'].casefold() in IMAGES
                      for pid in (row['pid'], row['parent']) if pid > 0}
            needed.update(item['identity']['pid'] for item in active_owned(session) if item['role'] == 'vr')
            readings = {pid: native.identity_sample(pid) for pid in needed}
            samples = {pid: copy.deepcopy(value) for pid, (value, _) in readings.items()}
            remaining()
            if _observe_retirements(session, rows, samples, native, remaining):
                rows = native.processes()
                remaining()
                continue
            additions = plan(rows, samples, active_owned(session), active_members(session),
                             session.state['launchIntents']['vr'], policy, original_exit=_original_exit(session))
            for item in additions:
                if digest(item['identity']['path']) != item['imageSha256']:
                    raise Refused('hash', 'Runtime image changed before child admission', current=item['identity'])
                remaining()
            _persist(session, additions, native.identity, remaining, process_inventory=native.processes)
            remaining()
            return rows
        except _UncommittedHelperMissing as error:
            # Discard a plan only if a new observation still sees no process at that PID.
            # This is neither custody nor proof of an exact exit.
            ident = error.details['identity']
            remaining()
            fresh = native.processes()
            by_pid = inventory(fresh)
            current = native.identity(ident['pid'])
            remaining()
            if ident['pid'] in by_pid or current is not None or clock.monotonic() >= settle_end:
                session.log('vr-custody-refused', **error.details)
                raise
            discarded_helpers[ident['pid']] = ident
            captures = getattr(session, '_vr_exit_captures', {})
            owned = {_key(row['identity']) for row in active_owned(session)}
            for item in additions:
                key = _key(item['identity'])
                if key not in owned:
                    capture = captures.pop(key, None)
                    if capture is not None:
                        capture.close()
            session.log('vr-uncommitted-helper-discarded', **error.details,
                        pidAbsentFromInventory=True, noProcessAction=True)
            rows = fresh
        except _WaitExpired:
            raise  # Outer heartbeat transition cancellation is not a custody failure.
        except Refused as error:
            row = error.details.get('row') or {}
            known = next((item['identity'] for item in active_members(session)
                          if item['identity']['pid'] == row.get('pid')), None)
            # A web child can lose its queryable path for several seconds while
            # the monitor is draining it. Do not let the two-second discovery
            # loop destroy our only retained handle. No inventory, retirement,
            # adoption or close is authorized by a pending observation.
            if (error.details['stage'] == 'identity' and error.details['identity'] is None
                    and not discarded_helpers and _draining_helper(session, row, known)):
                remaining()
                _quit_remaining(session, clock)
                session.log('vr-quit-helper-pending', row=row, identity=known, noProcessAction=True)
                if getattr(session, 'heartbeat_thread_id', None) == threading.get_ident():
                    return []  # heartbeat skips ancestry work, never declares quiescence
                raise _AwaitHelper('identity', 'Awaiting owned helper after monitor close', row, known) from error
            # ERROR_INVALID_PARAMETER (87) on OpenProcess for a positive PID
            # can reflect a vanished child. Access denied and failed handle
            # queries are never absence, nor is this proof of a process exit.
            if (error.details['stage'] == 'identity' and known is None
                    and row.get('name','').casefold() == 'vrwebhelper.exe'
                    and readings.get(row['pid']) == (None, 87) and clock.monotonic() < settle_end):
                fresh = _vanished_webhelper(session, native, rows, samples, row, policy,
                                            remaining, clock, settle_end)
                if fresh is not None:
                    discarded_helpers[row['pid']] = None
                    session.log('vr-stale-helper-snapshot', row=row, parent=samples[row['parent']],
                                absentInventories=2, openError=87, noProcessAction=True)
                    rows = fresh
                    continue
            # Only a previously certified owned PID may be a Toolhelp stale row.
            # Never infer absence from lookup(None): require a fresh inventory.
            settle = (error.details['stage'] == 'identity' and known is not None and
                      error.details['identity'] is None and
                      row.get('name','').casefold() == Path(known['path']).name.casefold() and
                      clock.monotonic() < settle_end)
            if not settle:
                root_exit = _original_exit(session)
                root_transition = (root_exit is not None and error.details['stage'] == 'commit' and
                                   error.details['identity'] == root_exit[0] and clock.monotonic() < settle_end)
                if not root_transition:
                    session.log('vr-custody-refused', **error.details)
                    raise
                session.log('vr-retained-parent-resample', identity=root_exit[0],
                            parentExitFiletime=root_exit[1], noProcessAction=True)
            session.log('vr-owned-identity-pending', identity=known, row=row, noProcessAction=True)
            clock.sleep(max(0, min(.05, remaining(), settle_end-clock.monotonic())))
            rows = native.processes()
            remaining()


def shutdown_order(rows, members):
    """Only one owned room and one monitor may receive normal close requests."""
    by_pid = {row['identity']['pid']: row for row in members}
    live = [row for row in rows if row['name'].casefold() in IMAGES]
    rooms = [row['pid'] for row in live if row['name'].casefold() == 'steamvr_room_setup.exe']
    monitors = [row['pid'] for row in live if row['name'].casefold() == 'vrmonitor.exe']
    if len(rooms) > 1 or len(monitors) > 1 or any(pid not in by_pid for pid in rooms+monitors):
        raise Refused('shutdown', 'Owned room/monitor is missing or ambiguous')
    return rooms + monitors


def shutdown(session, native, clock):
    """Room first, then one monitor quit-all; all helpers are observation-only."""
    end = None
    while True:
        session.guard_shutdown()
        try:
            rows = discover(session, native, clock)
        except _AwaitHelper:
            # Release session.lock so that the heartbeat can keep running.
            # Repeat the foreign-game guard and the full two-inventory checks.
            clock.sleep(min(.1, _quit_remaining(session, clock)))
            continue
        live = [row for row in rows if row['name'].casefold() in IMAGES]
        if not live:
            release_original_root(session)
            return # Positive retirement + fresh complete quiescence allow restoration, never guessed process absence.
        state = session.state['vrProcessCustody']
        if 'shutdownDeadline' not in state:
            budget = min(60, _remaining(session, clock))
            state['shutdownDeadline'] = {'monotonic': clock.monotonic()+budget, 'wall': clock.time()+budget}
            session.save()
        cap = state['shutdownDeadline']
        end = cap['monotonic']
        _remaining(session, clock, end)
        if clock.time() >= cap['wall']:
            raise Refused('deadline', 'Original shutdown wall deadline expired; no process action')
        ordered = shutdown_order(rows, active_members(session))
        intents = state['shutdownIntents']
        unknown = any(item['outcome'] == 'unknown' for item in intents)
        if ordered and not unknown:
            member = next(item for item in active_members(session) if item['identity']['pid'] == ordered[0])
            ident = member['identity']
            prior = next((item for item in intents if item['identity'] == ident), None)
            if prior is None:
                if native.identity(ident['pid']) != ident:
                    raise Refused('shutdown', 'Exact owned identity changed before close', current=ident)
                session.guard_shutdown()
                prior = {'identity': copy.deepcopy(ident), 'at': clock.time(), 'outcome': 'unknown',
                         'route': 'normal-room-close' if member['kind']=='startup-scene' else 'normal-monitor-quit-all'}
                intents.append(prior);session.save()
                # Recheck after durable intent; replacement/unknown never receives the request.
                session.guard_shutdown()
                discover(session, native, clock) # A foreign VR child appearing after intent also blocks the close.
                _remaining(session, clock, end)
                if native.identity(ident['pid']) != ident:
                    raise Refused('shutdown', 'Exact owned identity changed after close intent', current=ident)
                _remaining(session, clock, end)
                if clock.time() >= cap['wall']:
                    raise Refused('deadline', 'Original shutdown wall deadline expired; no process action')
                receipt = native.close(ident)
                # PostMessage success confirms queueing only. It cannot certify
                # that the monitor handled the message or that anything exited.
                prior['postAccepted'] = (isinstance(receipt, dict) and receipt.get('requested') is True
                                         and any(window.get('accepted') is True
                                                 for window in receipt.get('windows', [])))
                prior['outcome'] = 'response-observed';session.save()
                session.log('vr-owned-child-close', member=member, route=prior['route'])
        # A known close is not repeated. Unknown outcomes and supervised helper remnants
        # receive read-only settlement, with no guessed monitor/helper/force fallback.
        clock.sleep(min(.1, _remaining(session, clock, end), max(0,cap['wall']-clock.time())))
