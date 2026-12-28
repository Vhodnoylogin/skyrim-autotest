"""Offline custody regressions ported from authored 2026-11-18/20 controls.

Custody source: r04's c4e42698 digest, compared after line-ending normalization. Prior
fixture PIDs/name/tree shapes are synthetic anchors, never live lookup targets.
Archived log/file dependencies and private startup-wrapper imports are absent.
"""
import copy
from contextlib import nullcontext
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import vr_process_custody as custody
from skyrim_autotest import runner


def birth(wall):
    return int((wall + 11_644_473_600) * 10_000_000)


class Clock:
    def __init__(self):
        self.wall = 1795015936.483168
        self.tick = 100.
        self.on_sleep = None
    def time(self): return self.wall
    def monotonic(self): return self.tick
    def sleep(self, amount):
        if amount < 0: raise AssertionError('negative sleep')
        self.wall += amount
        self.tick += amount
        if self.on_sleep: self.on_sleep()


class Native:
    def __init__(self, rows, ids):
        self.rows, self.ids = copy.deepcopy(rows), copy.deepcopy(ids)
        self.actions = []
        self.restart = False
        self.exited = set()
        self.ignore_close = False
        self.stale_once = []
    def processes(self):
        if self.stale_once:
            return copy.deepcopy(self.stale_once.pop(0))
        return copy.deepcopy(self.rows)
    def identity(self, pid): return copy.deepcopy(self.ids.get(pid))
    def identity_sample(self, pid):
        ident = self.identity(pid)
        return ident, 0 if ident else 87
    def alive(self, ident): return ident is not None and self.identity(ident['pid']) == ident
    def _remove(self, ident):
        self.exited.add((ident['pid'],ident['birth'],ident['path']))
        self.ids.pop(ident['pid'], None)
        self.rows = [row for row in self.rows if row['pid'] != ident['pid']]
    def close(self, ident):
        if not self.alive(ident): raise AssertionError('close without exact live identity')
        self.actions.append(('close', ident['pid']))
        # Actual failure parent shape: surviving room setup can reconnect after
        # producer shutdown. This is a simulated consequence, not a live rerun.
        if Path(ident['path']).name in ('vrserver.exe', 'vrmonitor.exe') and 40336 in self.ids:
            self.restart = True
        if not self.ignore_close:
            self._remove(ident)
            if Path(ident['path']).name == 'vrmonitor.exe':
                for value in list(self.ids.values()):
                    if Path(value['path']).name.casefold() in custody.IMAGES:self._remove(value)
    def terminate(self, ident):
        if not self.alive(ident): raise AssertionError('terminate without exact live identity')
        self.actions.append(('terminate', ident['pid']))
        self._remove(ident)


class ExitCapture:
    def __init__(self, ident, native): self.ident,self.native,self.closed=copy.deepcopy(ident),native,False
    def snapshot(self):
        ended=(self.ident['pid'],self.ident['birth'],self.ident['path']) in self.native.exited
        return {'status':'exited' if ended else 'running' if self.native.identity(self.ident['pid'])==self.ident else 'unavailable',
                'identityVerified':True,'identity':copy.deepcopy(self.ident),'handleRetained':not self.closed}
    def close(self):self.closed=True;return {'closed':True}
    def exact_exit_filetime(self): return None


class Session:
    def __init__(self, policy, clock, native):
        self.lock = threading.RLock()
        self.native, self.clock = native, clock
        self.logs, self.saved = [], []
        self.state = {'configuration': {'vr_process_custody': policy}, 'owned': [],
                      'runner': copy.deepcopy(native.ids[40432]),
                      'launchIntents': {'vr': {'at': clock.wall, 'directory': str(Path(policy['runtime'])/'bin/win64')}},
                      'deadline': clock.wall + 120}
    def save(self): self.saved.append(copy.deepcopy(self.state))
    def log(self, kind, **kwargs): self.logs.append((kind, kwargs))
    def guard_shutdown(self):
        if any(row['name'].casefold() in runner.GAME_NAMES for row in self.native.rows):
            raise RuntimeError('original foreign game guard')
    def discover(self): return custody.discover(self, self.native, self.clock)


class CustodyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = Path(self.temp.name).resolve()
        self.policy = {'mode': custody.MODE, 'moduleSha256': custody.digest(custody.__file__),
                       'runtime': str(self.runtime), 'images': {}}
        for name, (relative, _) in custody.IMAGES.items():
            file = self.runtime / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(('simulated-image:' + name).encode())
            self.policy['images'][name] = custody.digest(file)
        self.clock = Clock()
        specs = [(40432, 0, None, -2), (1340, 40432, 'vrstartup.exe', .01),
                 (15012, 1340, 'vrserver.exe', .2), (31156, 15012, 'vrcompositor.exe', 1.5),
                 (47832, 1340, 'vrmonitor.exe', 2.9), (40336, 47832, 'steamvr_room_setup.exe', 3.94),
                 (29648, 40336, 'vrwebhelper.exe', 4.1), (2724, 29648, 'vrwebhelper.exe', 4.2)]
        self.rows, self.ids = [], {}
        for pid, parent, name, seconds in specs:
            path = self.runtime / custody.IMAGES[name][0] if name else self.runtime/'python.exe'
            self.rows.append({'pid': pid, 'parent': parent, 'name': name or 'python.exe'})
            self.ids[pid] = {'pid': pid, 'birth': birth(self.clock.wall + seconds), 'path': str(path)}
        self.native = Native(self.rows, self.ids)
        self.session = Session(self.policy, self.clock, self.native)
        capture=patch.object(custody.process_exit,'capture',side_effect=lambda ident:ExitCapture(ident,self.native))
        capture.start();self.addCleanup(capture.stop)
        custody.seed(self.session, 1340, self.native)


    def admit(self): return custody.discover(self.session, self.native, self.clock)


    def test_fixed_point_admits_room_and_multiple_off_directory_helpers_reversed(self):
        self.native.rows.reverse()
        self.admit()
        members = self.session.state['vrProcessCustody']['members']
        self.assertEqual({item['identity']['pid'] for item in members}, set(self.ids)-{40432})
        self.assertEqual(sum(item['name'] == 'vrwebhelper.exe' for item in members), 2)
        self.assertTrue(all(row['role'] == 'vr' for row in self.session.state['owned']))
        self.assertEqual(self.native.actions, [])

    def watch_members(self):
        self.session.state['id'] = 'same-run'
        self.admit()
        watch = custody.GuardianCaptures()
        self.addCleanup(watch.close)
        watch.observe(self.session.state)
        return watch

    def test_guardian_holds_its_own_handles_and_requires_the_same_two_exit_observations(self):
        self.use_current_images()
        watch = self.watch_members()
        self.native._remove(self.ids[1340])
        self.admit()
        held = self.session._vr_exit_captures
        for handle in held.values():
            handle.close()
        self.session._vr_exit_captures = {}
        for pid, ident in list(self.native.ids.items()):
            if pid != 40432:
                self.native._remove(ident)
        with self.assertRaisesRegex(custody.Refused, 'UNKNOWN'):
            self.admit()
        self.assertEqual(watch.attach(self.session), 6)
        self.assertTrue(all(handle not in held.values() for handle in self.session._vr_exit_captures.values()))
        self.admit()
        self.assertEqual(custody.active_members(self.session), [])
        for record in self.session.state['vrProcessCustody']['retired']:
            for key in ('initialExitObservation', 'confirmationExitObservation'):
                self.assertEqual(record[key]['status'], 'exited')
                self.assertEqual(record[key]['identity'], record['identity'])
        self.assertEqual(self.native.actions, [])

    def test_guardian_never_transfers_a_launch_parent_or_overwrites_an_existing_observer(self):
        watch = self.watch_members()
        saved = self.session._vr_exit_captures
        self.assertEqual(watch.attach(self.session), 0)
        self.session._vr_exit_captures = {}
        self.assertEqual(watch.attach(self.session), 6)
        self.assertNotIn(custody._key(self.ids[1340]), self.session._vr_exit_captures)
        self.assertFalse(any(handle.closed for handle in saved.values()))
        watch.close()
        self.assertTrue(all(handle.closed for handle in self.session._vr_exit_captures.values()))

    def test_guardian_refuses_changed_binding_reused_pid_and_changed_certificate(self):
        watch = self.watch_members()
        self.session._vr_exit_captures = {}
        original = self.session.state
        for key, value in (('id', 'different'), ('runner', dict(self.ids[40432], birth=3)),
                           ('launchIntents', {'vr': {'at': 17}}), ('owned', [])):
            with self.subTest(key=key):
                self.session.state = dict(original, **{key: value})
                self.assertEqual(watch.attach(self.session), 0)
        self.session.state = copy.deepcopy(original)
        cert = next(c for c in self.session.state['vrProcessCustody']['members'] if c['identity']['pid'] == 2724)
        cert['parent'] = self.ids[40432]
        self.native.ids[15012]['birth'] += 1
        self.assertEqual(watch.attach(self.session), 4)
        for pid in (2724, 15012):
            self.assertNotIn(custody._key(self.ids[pid]), self.session._vr_exit_captures)
        self.assertEqual(self.native.actions, [])

    def test_guardian_cannot_create_a_past_exit_by_reopening_an_already_missing_image(self):
        self.session.state['id'] = 'original'
        self.admit()
        self.native._remove(self.ids[15012])
        watch = custody.GuardianCaptures()
        self.addCleanup(watch.close)
        watch.observe(self.session.state)
        self.session._vr_exit_captures = {}
        self.assertEqual(watch.attach(self.session), 5)
        with self.assertRaisesRegex(custody.Refused, 'UNKNOWN'):
            self.admit()

    def test_guardian_loop_only_supplies_observers_on_recovery_and_closes_them(self):
        from skyrim_autotest import guardian_startup, runner_monitor
        self.admit()
        state = self.session.state
        state.update(id='vr-observer', done=False, phase='stop-and-restore', guardianStartup={'status': 'ready'})
        alive = True
        def lost(_):
            nonlocal alive
            alive = False
        self.session._vr_exit_captures = {}
        self.session.cleanup = Mock(side_effect=lambda: state.update(restored=True))
        self.session.report = self.session.reopen_mo2 = Mock()
        with patch.object(runner, 'read_json', return_value=state), \
             patch.object(guardian_startup, 'startup_intent', return_value=None), \
             patch.object(runner_monitor, 'guardian_deadlines', return_value={'reasons': [], 'pulse': None}), \
             patch.object(runner.native, 'alive', side_effect=lambda _: alive), \
             patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'terminate') as terminate, \
             patch.object(runner.time, 'sleep', side_effect=lost), \
             patch.object(runner, 'Session', return_value=self.session):
            runner.guardian(self.runtime)
        terminate.assert_not_called()
        self.session.cleanup.assert_called_once()
        self.assertEqual(state['guardianRecovery']['retainedVrHandles'], 6)
        self.assertTrue(all(h.closed for h in self.session._vr_exit_captures.values()))
        self.assertEqual(state['result'], 'failed')


    def test_pid_zero_candidate_malformed_or_duplicate_sentinel_still_refused(self):
        for extra in [
                [{'pid':0,'parent':0,'name':'vrserver.exe'}],
                [{'pid':0,'parent':1,'name':'[System Process]'}],
                [{'pid':0,'parent':0,'name':'unknown.exe'}],
                [{'pid':0,'parent':0,'name':'[System Process]','extra':True}],
                [{'pid':-1,'parent':0,'name':'unknown.exe'}],
                [{'pid':0,'parent':0,'name':'[System Process]'}]*2]:
            with self.subTest(extra=extra):
                with self.assertRaises(custody.Refused):
                    custody.plan(self.native.rows+extra,self.native.ids,self.session.state['owned'],
                                 custody._members(self.session),self.session.state['launchIntents']['vr'],self.policy)
        self.assertEqual(self.native.actions,[])


    def test_pinned_image_and_policy_preflight(self):
        self.assertEqual(custody.preflight(self.policy, self.runtime)['mode'], custody.MODE)
        (self.runtime / custody.IMAGES['vrwebhelper.exe'][0]).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'runtime image changed'): custody.preflight(self.policy, self.runtime)
        with self.assertRaisesRegex(custody.Refused, 'Runtime image changed'): self.admit()
        self.assertEqual(len(self.session.state['owned']), 1)


    def use_current_images(self):
        current = {'mode': custody.CURRENT_MODE}
        snapshot = custody.preflight(current, self.runtime)
        self.session.state['configuration']['vr_process_custody'] = current
        self.session.state['preflight'] = {'runtime': str(self.runtime), 'vrProcessCustody': snapshot}
        return snapshot

    def test_current_images_do_not_refresh_while_resuming_custody(self):
        snapshot = self.use_current_images()
        initial_state = copy.deepcopy(self.session.state)
        name = 'vrserver.exe'
        changed_image = self.runtime / custody.IMAGES[name][0]
        changed_image.write_bytes(b'updated during the same run')
        with self.assertRaisesRegex(custody.Refused, 'Runtime image changed'):
            self.admit()
        new_snapshot = custody.preflight({'mode': custody.CURRENT_MODE}, self.runtime)
        self.assertNotEqual(snapshot['imageSha256'][name], new_snapshot['imageSha256'][name])
        self.assertEqual(self.session.state, initial_state)
        self.assertEqual(self.native.actions, [])

    def test_current_images_need_the_original_complete_snapshot(self):
        snapshot = self.use_current_images()
        for replacement in (None, {**snapshot, 'imageSha256': {}}):
            with self.subTest(replacement=replacement):
                self.session.state['preflight']['vrProcessCustody'] = replacement
                initial_owned = copy.deepcopy(self.session.state['owned'])
                with self.assertRaises(custody.Refused):
                    self.admit()
                self.assertEqual(self.session.state['owned'], initial_owned)
                self.assertEqual(self.native.actions, [])

    def test_changed_current_startup_image_refuses_before_popen_or_launch_intent(self):
        self.use_current_images()
        state = self.session.state
        state['launchIntents'].clear()
        image = self.runtime / custody.IMAGES['vrstartup.exe'][0]
        original = image.read_bytes()
        image.write_bytes(b'updated after preflight')
        session = SimpleNamespace(state=state, save=Mock(), lock=threading.RLock())
        with patch.object(runner.subprocess, 'Popen') as popen, \
             patch.object(custody, 'seed') as seed:
            with self.assertRaises(custody.Refused):
                runner.Session.spawn(session, [str(image)], 'vr')
            popen.assert_not_called()
            session.save.assert_not_called()
            self.assertEqual(state['launchIntents'], {})

            image.write_bytes(original)
            self.assertIs(runner.Session.spawn(session, [str(image)], 'vr'), popen.return_value)
            popen.assert_called_once()
            session.save.assert_called_once()
            seed.assert_called_once()
            self.assertIn('vr', state['launchIntents'])

    def test_discovery_cannot_observe_startup_before_root_is_seeded(self):
        self.use_current_images()
        state = self.session.state
        state['launchIntents'].clear()
        image = self.runtime / custody.IMAGES['vrstartup.exe'][0]
        session = SimpleNamespace(state=state, save=Mock(), lock=threading.RLock())
        observations = []
        attempted = threading.Event()
        seeded = threading.Event()

        def observe():
            acquired = session.lock.acquire(blocking=False)
            observations.append(acquired)
            if acquired:
                session.lock.release()
            attempted.set()
            with session.lock:
                observations.append(seeded.is_set())

        observer = threading.Thread(target=observe)

        def start(*args, **kwargs):
            self.assertIn('vr', state['launchIntents'])
            observer.start()
            self.assertTrue(attempted.wait(2))
            return SimpleNamespace(pid=1340)

        with patch.object(runner.subprocess, 'Popen', side_effect=start), \
             patch.object(custody, 'seed', side_effect=lambda *_: seeded.set()):
            runner.Session.spawn(session, [str(image)], 'vr')
        observer.join(2)
        self.assertEqual(observations, [False, True])

    def test_wrong_image_with_known_name_refused(self):
        self.native.ids[29648]['path'] = str(self.runtime/'wrong/vrwebhelper.exe')
        with self.assertRaisesRegex(custody.Refused, 'different exact image'): self.admit()
        self.assertEqual(len(self.session.state['owned']), 1)


    def test_foreign_parent_and_missing_parent_refused(self):
        for parent in [40432, 999999]:
            with self.subTest(parent=parent):
                self.native.rows = copy.deepcopy(self.rows)
                next(row for row in self.native.rows if row['pid'] == 40336)['parent'] = parent
                with self.assertRaises(custody.Refused): self.admit()
        self.assertEqual(self.native.actions, [])


    def test_parent_pid_reuse_and_impossible_intermediate_birth_refused(self):
        self.admit()
        self.native.ids[47832]['birth'] += 100
        with self.assertRaisesRegex(custody.Refused, 'Owned PID was reused'): self.admit()
        self.native = Native(self.rows, self.ids)
        self.session = Session(self.policy, self.clock, self.native)
        custody.seed(self.session, 1340, self.native)
        self.native.ids[40336]['birth'] = self.native.ids[29648]['birth'] + 1
        with self.assertRaisesRegex(custody.Refused, 'Parent born after child'): self.admit()


    def test_old_child_refused(self):
        self.native.ids[29648]['birth'] = birth(self.clock.wall - .01)
        with self.assertRaisesRegex(custody.Refused, 'predates'): self.admit()


    def test_incomplete_inventory_cannot_hide_live_owned_vr_process(self):
        self.admit()
        self.native.rows=[]
        with self.assertRaisesRegex(custody.Refused,'absent from complete inventory'): self.admit()
        self.assertEqual(self.native.actions,[])


    def test_owned_pid_new_process_name_is_not_accepted_as_runtime_disappearance(self):
        self.admit()
        next(row for row in self.native.rows if row['pid']==2724)['name']='other.exe'
        with self.assertRaisesRegex(custody.Refused,'different process name'): self.admit()
        self.assertEqual(self.native.actions,[])


    def test_new_unidentifiable_child_terminal_without_settlement_or_action(self):
        self.native.ids.pop(29648)
        before = self.clock.tick
        with self.assertRaisesRegex(custody.Refused, 'transient or unidentifiable'): self.admit()
        self.assertEqual(self.clock.tick, before)
        self.assertEqual(self.native.actions, [])

    def _stale_helper(self):
        self.admit()
        row = {'pid':35284, 'parent':29648, 'name':'vrwebhelper.exe'}
        self.native.stale_once = [self.native.rows + [row]]
        return row

    def test_missing_leaf_is_resampled_without_adoption_retirement_or_close(self):
        row = self._stale_helper()
        before = copy.deepcopy(self.session.state)
        with patch.object(self.native, 'processes', wraps=self.native.processes) as snapshots:
            seen = self.admit()
        self.assertGreaterEqual(snapshots.call_count, 3)
        self.assertEqual(seen, self.native.rows)
        self.assertEqual(self.session.state, before)
        self.assertEqual(self.native.actions, [])
        receipts = [v for k,v in self.session.logs if k == 'vr-stale-helper-snapshot']
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]['row'], row)
        self.assertEqual(receipts[0]['parent'], self.native.ids[row['parent']])
        self.assertEqual(receipts[0]['absentInventories'], 2)
        self.assertTrue(receipts[0]['noProcessAction'])

    def test_missing_webhelper_needs_original_parent_leaf_and_confirmed_disappearance(self):
        for why in ('access', 'query', 'parent', 'foreign', 'producer', 'dependent',
                    'visible', 'reused', 'second', 'unknown', 'orphan', 'late', 'incomplete'):
            with self.subTest(why=why):
                row = self._stale_helper()
                stale = self.native.stale_once[0]
                if why == 'parent': row['parent'] = 999
                if why == 'foreign': row['parent'] = 40432
                if why == 'producer': row['name'] = 'vrserver.exe'
                if why == 'dependent': stale.append(dict(pid=999, parent=row['pid'], name='dependent.exe'))
                if why == 'visible': self.native.stale_once.append(stale)
                if why == 'second': self.native.stale_once.extend([self.native.rows, stale])
                if why == 'orphan': self.native.stale_once.append([x for x in self.native.rows if x['pid'] != row['parent']])
                if why == 'incomplete': self.native.stale_once.append([*self.native.rows, self.native.rows[0]])
                calls = 0
                lookup = self.native.identity_sample
                def probe(pid):
                    nonlocal calls
                    if pid != row['pid']: return lookup(pid)
                    calls += 1
                    if why == 'access': return None, 5
                    if why == 'query': return None, 0
                    if why == 'unknown' and calls > 1: return None, 5
                    if why == 'reused' and calls > 1:
                        return dict(self.ids[29648],pid=pid), 0
                    if why == 'late' and calls > 1: self.clock.tick += 3
                    return None, 87
                before = copy.deepcopy(self.session.state)
                with patch.object(self.native, 'identity_sample', side_effect=probe):
                    with self.assertRaises(custody.Refused): self.admit()
                self.assertEqual(self.native.actions, [])
                self.assertEqual(self.session.state, before)
                self.assertFalse(any(k=='vr-stale-helper-snapshot' for k,_ in self.session.logs))
                self.native.stale_once.clear()


    def test_owned_stale_row_requires_fresh_disappearance_and_settles_readonly(self):
        self.admit()
        old_rows = copy.deepcopy(self.native.rows)
        self.native._remove(self.native.ids[2724])
        self.native.stale_once = [old_rows]
        self.admit()
        self.assertGreater(self.clock.tick, 100)
        self.assertEqual(self.native.actions, [])
        self.assertTrue(any(kind == 'vr-owned-identity-pending' for kind, _ in self.session.logs))


    def test_owned_unidentifiable_stale_row_never_disappears_is_bounded_failure(self):
        self.admit()
        self.native.ids.pop(2724)
        with self.assertRaises(custody.Refused): self.admit()
        self.assertLessEqual(self.clock.tick, 102.0001)
        self.assertEqual(self.native.actions, [])


    def test_no_new_child_through_historical_dead_parent_but_owned_child_retains_custody(self):
        self.admit()
        self.native._remove(self.native.ids[40336])
        self.admit()  # Previously certified descendants retain exact custody.
        self.native.ids[777] = {'pid':777, 'birth':birth(self.clock.wall+5),
                                'path':str(self.runtime/custody.IMAGES['vrwebhelper.exe'][0])}
        self.native.rows.append({'pid':777,'parent':40336,'name':'vrwebhelper.exe'})
        with self.assertRaisesRegex(custody.Refused, 'no live identifiable parent'): self.admit()


    def test_commit_rechecks_exact_candidate_and_parent_without_replacement_adoption(self):
        for target in (29648, 40336):
            with self.subTest(target=target):
                native = Native(self.rows, self.ids)
                session = Session(self.policy, self.clock, native)
                custody.seed(session, 1340, native)
                additions = custody.plan(native.rows, native.ids, session.state['owned'],
                    custody._members(session), session.state['launchIntents']['vr'], self.policy)
                native.ids[target]['birth'] += 1
                with self.assertRaisesRegex(custody.Refused, 'changed before custody commit'):
                    custody._persist(session, additions, native.identity)
                self.assertEqual(len(session.state['owned']), 1)


    def test_disappearing_uncommitted_helper_is_discarded_without_custody_or_exit_claim(self):
        ident = self.native.ids[2724]
        lookup = self.native.identity
        helper_reads = 0

        def during_commit(pid):
            nonlocal helper_reads
            if pid == ident['pid']:
                helper_reads += 1
                if helper_reads == 2:
                    self.native._remove(ident)
            return lookup(pid)

        with patch.object(self.native, 'identity', side_effect=during_commit):
            rows = self.admit()

        self.assertNotIn(ident['pid'], custody.inventory(rows))
        state = self.session.state['vrProcessCustody']
        self.assertEqual({row['identity']['pid'] for row in state['members']},
                         set(self.ids) - {40432, ident['pid']})
        self.assertEqual(state.get('retired', []), [])
        self.assertEqual(self.native.actions, [])
        events = [event for kind, event in self.session.logs if kind == 'vr-uncommitted-helper-discarded']
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['identity'], ident)
        self.assertTrue(events[0]['pidAbsentFromInventory'] and events[0]['noProcessAction'])

    def test_uncommitted_helper_with_stale_or_reused_pid_still_refuses_custody(self):
        for replacement in (False, True):
            with self.subTest(replacement=replacement):
                native = Native(self.rows, self.ids)
                session = Session(self.policy, self.clock, native)
                custody.seed(session, 1340, native)
                lookup = native.identity
                helper_reads = 0

                def during_commit(pid):
                    nonlocal helper_reads
                    if pid == 2724:
                        helper_reads += 1
                        if helper_reads == 2:
                            native.ids.pop(pid)
                            if replacement:
                                native.ids[pid] = dict(self.ids[pid], birth=self.ids[pid]['birth'] + 1)
                                native.rows = [row for row in native.rows if row['pid'] != pid]
                            return None
                    return lookup(pid)

                with patch.object(native, 'identity', side_effect=during_commit):
                    with self.assertRaisesRegex(custody.Refused, 'Candidate identity changed before custody commit'):
                        session.discover()

                self.assertEqual(len(session.state['owned']), 1)
                self.assertEqual(native.actions, [])
                self.assertFalse(any(kind == 'vr-uncommitted-helper-discarded' for kind, _ in session.logs))

    def test_missing_owned_helper_without_exact_exit_remains_unresolved(self):
        self.admit()
        ident = self.native.ids[2724]
        self.session._vr_exit_captures.pop(custody._key(ident)).close()
        self.native._remove(ident)

        with self.assertRaisesRegex(custody.Refused, 'Exact owned exit is UNKNOWN; no retirement'):
            self.admit()

        self.assertEqual(self.session.state['vrProcessCustody'].get('retired', []), [])
        self.assertEqual(self.native.actions, [])


    def test_room_then_monitor_normal_quitall_does_not_kill_supervised_leaves(self):
        self.admit();custody.shutdown(self.session,self.native,self.clock)
        self.assertEqual(self.native.actions,[('close',40336),('close',47832)])
        self.assertFalse(self.native.restart)
        self.assertEqual(len(self.session.state['vrProcessCustody']['members']),7)
        self.assertEqual(len(self.session.state['vrProcessCustody']['retired']),7)

    def pending_helpers(self, delay):
        # Some Chromium children stop exposing their image before they disappear
        # from Toolhelp. The retained, verified handles remain open throughout.
        self.admit()
        self.session.state['phase'] = 'stop-and-restore'
        close, sample = self.native.close, self.native.identity_sample
        pending = {}

        def closing(ident):
            if ident['pid'] != 47832:
                return close(ident)
            self.native.actions.append(('close', ident['pid']))
            for item in list(self.native.ids.values()):
                if item['pid'] in (2724, 29648):
                    pending[item['pid']] = self.clock.tick + delay + (item['pid'] == 2724)
                elif item['pid'] != 40432:
                    self.native._remove(item)
            return {'requested': True, 'windows': [{'accepted': True}]}

        def advance():
            for pid, end in list(pending.items()):
                if self.clock.tick >= end:
                    self.native._remove(self.ids[pid])
                    del pending[pid]

        self.native.close = closing
        self.native.identity_sample = lambda pid: (None, 0) if pid in pending else sample(pid)
        self.clock.on_sleep = advance

    def test_previously_owned_helpers_settle_under_original_quit_deadline(self):
        self.pending_helpers(5)
        custody.shutdown(self.session, self.native, self.clock)
        self.assertEqual(self.native.actions, [('close', 40336), ('close', 47832)])
        self.assertTrue(106 <= self.clock.tick < 107)
        records = self.session.state['vrProcessCustody']['retired']
        self.assertEqual(len(records), 7)
        for record in records:
            self.assertEqual(record['reason'], 'exact-exit')
            for key in ('initialExitObservation', 'confirmationExitObservation'):
                self.assertEqual(record[key]['identity'], record['identity'])
                self.assertEqual(record[key]['status'], 'exited')

    def test_quitting_helper_cannot_extend_the_shutdown_deadline(self):
        self.pending_helpers(80)
        self.session.state['vrProcessCustody']['shutdownDeadline'] = {
            'monotonic': self.clock.tick + 4, 'wall': self.clock.wall + 4}
        with self.assertRaisesRegex(custody.Refused, 'deadline'):
            custody.shutdown(self.session, self.native, self.clock)
        self.assertLessEqual(self.clock.tick, 104.001)
        self.assertEqual(self.native.actions, [('close', 40336), ('close', 47832)])
        self.assertEqual({m['identity']['pid'] for m in custody.active_members(self.session)
                          if m['name'] == 'vrwebhelper.exe'}, {2724, 29648})

    def test_heartbeat_during_pending_quit_cannot_adopt_or_retire_a_helper(self):
        self.pending_helpers(3)
        advance = self.clock.on_sleep
        checked = []

        def during_wait():
            advance()
            if len(self.native.actions) != 2 or checked:
                return
            prior = copy.deepcopy(self.session.state)
            self.session.heartbeat_thread_id = threading.get_ident()
            try:
                self.assertEqual(self.session.discover(), [])
            finally:
                self.session.heartbeat_thread_id = None
            self.assertEqual(self.session.state, prior)
            checked.append(True)

        self.clock.on_sleep = during_wait
        custody.shutdown(self.session, self.native, self.clock)
        self.assertEqual(checked, [True])
        self.assertEqual(custody.active_members(self.session), [])

    def test_pending_quit_checks_foreign_game_again_before_every_poll(self):
        self.pending_helpers(10)
        def foreign():
            if len(self.native.actions) == 2:
                self.native.rows.append({'name': 'SkyrimVR.exe', 'pid': 906, 'parent': 7})
        self.clock.on_sleep = foreign
        with self.assertRaisesRegex(RuntimeError, 'foreign game guard'):
            custody.shutdown(self.session, self.native, self.clock)
        self.assertLess(self.clock.tick, 101)
        self.assertEqual(self.native.actions, [('close', 40336), ('close', 47832)])

    def test_only_a_certified_helper_after_acknowledged_quit_can_wait(self):
        self.admit()
        state = self.session.state
        state['phase'] = 'stop-and-restore'
        ledger = state['vrProcessCustody']
        ledger['shutdownDeadline'] = {'monotonic': 110, 'wall': self.clock.wall + 10}
        intent = {'identity': self.ids[47832], 'route': 'normal-monitor-quit-all', 'outcome': 'unknown'}
        ledger['shutdownIntents'].append(intent)
        row = next(row for row in self.rows if row['pid'] == 2724)
        def eligible(**changes):
            return custody._draining_helper(self.session, {**row, **changes}, self.ids[2724])
        self.assertFalse(eligible())
        intent['outcome'] = 'response-observed'
        self.assertFalse(eligible())
        intent['postAccepted'] = False
        self.assertFalse(eligible())
        intent['postAccepted'] = True
        self.assertTrue(eligible())
        self.assertFalse(eligible(parent=40432))
        self.assertFalse(eligible(name='vrserver.exe'))
        state['phase'] = 'gameplay'
        self.assertFalse(eligible())
        state['phase'] = 'stop-and-restore'
        intent['identity'] = dict(self.ids[47832], birth=1)
        self.assertFalse(eligible())
        intent['identity'] = self.ids[47832]
        handle = self.session._vr_exit_captures.pop(custody._key(self.ids[2724]))
        self.assertFalse(eligible())
        handle.close()
        self.session._vr_exit_captures[custody._key(self.ids[2724])] = handle
        self.assertFalse(eligible())


    def test_foreign_scene_appearing_during_cleanup_stops_before_producer_action(self):
        self.admit()
        original_close = self.native.close
        def close(ident):
            original_close(ident)
            if ident['pid'] == 40336:
                self.native.ids[888] = {'pid':888,'birth':birth(self.clock.wall+8),
                    'path':str(self.runtime/custody.IMAGES['steamvr_room_setup.exe'][0])}
                self.native.rows.append({'pid':888,'parent':40432,'name':'steamvr_room_setup.exe'})
        self.native.close = close
        with self.assertRaisesRegex(custody.Refused, 'no currently live exact owned ancestry'):
            custody.shutdown(self.session,self.native,self.clock)
        self.assertEqual(self.native.actions,[('close',40336)])


    def test_original_deadline_expired_before_shutdown_produces_zero_actions(self):
        self.admit()
        self.session.state['deadline'] = self.clock.wall
        with self.assertRaisesRegex(custody.Refused,'deadline expired'):
            custody.shutdown(self.session,self.native,self.clock)
        self.assertEqual(self.native.actions,[])


    def test_normal_owned_close_stale_toolhelp_row_settles_before_next_action(self):
        self.admit()
        close = self.native.close
        def stale_close(ident):
            old_rows = copy.deepcopy(self.native.rows)
            close(ident)
            self.native.stale_once = [old_rows]
        self.native.close = stale_close
        custody.shutdown(self.session,self.native,self.clock)
        self.assertEqual(sum(action=='close' for action,_ in self.native.actions),2)
        self.assertFalse(any(action=='terminate' for action,_ in self.native.actions))
        self.assertTrue(any(kind=='vr-owned-identity-pending' for kind,_ in self.session.logs))


    def test_unknown_close_intent_is_readonly_bounded_and_never_forced_by_recovery(self):
        self.admit();ident=copy.deepcopy(self.native.ids[2724])
        self.session.state['vrProcessCustody']['shutdownIntents'].append(
            {'identity':ident,'at':self.clock.wall,'outcome':'unknown'})
        with self.assertRaisesRegex(custody.Refused,'deadline expired'):
            custody.shutdown(self.session,self.native,self.clock)
        self.assertEqual(self.native.actions,[])
        self.assertEqual(len(self.session.state['vrProcessCustody']['shutdownIntents']),1)


    def test_os_sentinel_is_retained_without_process_lookup_or_adoption(self):
        sentinel = {'pid': 0, 'parent': 0, 'name': '[System Process]'}
        self.native.rows.append(sentinel)
        lookup = self.native.identity
        def positive_only(pid):
            self.assertGreater(pid, 0)
            return lookup(pid)
        self.native.identity = positive_only
        self.assertIn(sentinel, self.admit())
        self.assertEqual(len(self.session.state['owned']), 7)
        self.assertFalse(any(row['identity']['pid'] == 0 for row in self.session.state['owned']))

    def test_unproved_original_dead_parent_cannot_admit_orphan_tree(self):
        # Sanitized shape of the retained startup orphan-tree failure.
        self.native._remove(self.native.ids[1340])
        with self.assertRaisesRegex(custody.Refused, 'no live identifiable parent'):
            custody.plan(self.native.rows, self.native.ids, [], [],
                         self.session.state['launchIntents']['vr'], self.policy)
        self.assertEqual(self.native.actions, [])

    def test_exact_source_pin_and_complete_runtime_policy_are_required(self):
        self.assertEqual(custody.configuration(self.policy)['moduleSha256'], custody.digest(custody.__file__))
        wrong = dict(self.policy, moduleSha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'persisted source pin'):
            custody.configuration(wrong)
        missing = copy.deepcopy(self.policy)
        missing['images'].pop('vrwebhelper.exe')
        with self.assertRaisesRegex(ValueError, 'complete fixed image catalogue'):
            custody.configuration(missing)
        with self.assertRaisesRegex(ValueError, 'OpenVR registration'):
            custody.preflight(self.policy, self.runtime / 'different-runtime')

    def test_repeated_phase_cannot_extend_original_discovery_deadline(self):
        self.admit()
        self.clock.sleep(121)
        self.session.state['deadline'] = self.clock.wall + 120
        with self.assertRaisesRegex(custody.Refused, 'deadline expired'):
            self.admit()
        self.assertEqual(self.native.actions, [])

    def test_expired_old_phase_heartbeat_returns_no_rows_or_authority(self):
        class ChangingLock:
            released = False
            def acquire(inner, timeout):
                self.clock.sleep(121)
                self.session.state.update(phase='new-phase', deadline=self.clock.wall + 120)
                return True
            def release(inner): inner.released = True
        lock = ChangingLock()
        self.session.lock = lock
        self.session.heartbeat_thread_id = threading.get_ident()
        with patch.object(self.native, 'processes', wraps=self.native.processes) as inventory:
            self.assertEqual(self.admit(), [])
        inventory.assert_not_called()
        self.assertTrue(lock.released)
        self.assertEqual(len(self.session.state['owned']), 1)
        self.assertEqual(self.native.actions, [])


TICKS = 116_444_736_000_000_000
RUNTIME = str(Path(tempfile.gettempdir()) / 'synthetic-retained-steamvr')
ROOT = {'pid': 110, 'birth': TICKS + 10_000_000, 'path': f'{RUNTIME}/bin/win64/vrstartup.exe'}
CHILD = {'pid': 120, 'birth': TICKS + 20_000_000, 'path': f'{RUNTIME}/bin/win64/vrmonitor.exe'}
EXIT = TICKS + 30_000_000
ROOT_CERT = {'identity': ROOT, 'origin': 'original-explicit-spawn', 'name': 'vrstartup.exe'}
CHILD_ROW = {'pid': CHILD['pid'], 'parent': ROOT['pid'], 'name': 'vrmonitor.exe'}
POLICY = {'runtime': RUNTIME, 'images': {name: 'a'*64 for name in custody.IMAGES}}


def certificate(origin='fresh-live-owned-parent'):
    return {'identity': CHILD, 'parent': ROOT, 'name': 'vrmonitor.exe', 'kind':'producer',
            'origin': origin, 'imageSha256': 'a'*64}


def recovery_session(retired):
    lookup = {'identity': ROOT, 'role': 'vr'}
    state = {'owned': [lookup], 'vrProcessCustody': {
        'members': [ROOT_CERT], 'retired': [{'identity': ROOT}] if retired else []}}
    root_capture = Mock()
    root_capture.exact_exit_filetime.return_value = EXIT
    root_capture.snapshot.return_value = {'status':'exited','identityVerified':True,'identity':ROOT}
    child_capture = Mock()
    child_capture.snapshot.return_value = {'status':'running','identityVerified':True,'identity':CHILD}
    captures = {custody._key(ROOT): root_capture, custody._key(CHILD): child_capture}
    return SimpleNamespace(state=state, lock=threading.RLock(), save=Mock(), log=Mock(),
                           _vr_exit_captures=captures)


class RetainedParent(unittest.TestCase):
    def test_late_discovery_admits_child_and_current_descendant(self):
        child_of_child = {'pid':130,'parent':CHILD['pid'],'name':'vrcompositor.exe'}
        ident = {'pid':130,'birth':EXIT+1,'path':f'{RUNTIME}/bin/win64/vrcompositor.exe'}
        order = custody.plan([child_of_child, CHILD_ROW], {130:ident,120:CHILD,110:None},
                             [],[],{'at':.5},POLICY,original_exit=(ROOT, EXIT))
        self.assertEqual(order[0],certificate(custody.RETAINED_PARENT))
        self.assertEqual(order[1]['parent'], CHILD)
        self.assertEqual(order[1]['origin'],'fresh-live-owned-parent')


    def test_refuses_reused_parent_or_child_outside_exact_window(self):
        for parent, exit_time in ((None,CHILD['birth']), (None,CHILD['birth']-1),
                                  ({**ROOT,'birth':EXIT+1},EXIT)):
            with self.subTest(parent=parent, exit=exit_time), self.assertRaises(custody.Refused):
                custody.plan([CHILD_ROW], {120:CHILD,110:parent},[],[],{'at':.5},POLICY,
                             original_exit=(ROOT,exit_time))
        with self.assertRaises(custody.Refused):
            custody.plan([CHILD_ROW], {120:CHILD,110:None},[],[],{'at':.5},POLICY)


    def test_retired_launcher_commit_keeps_original_out_of_active_set(self):
        session = recovery_session(retired=True)
        custody._persist(session,[certificate(custody.RETAINED_PARENT)],{120:CHILD}.get,
                         process_inventory=lambda: [CHILD_ROW])
        self.assertEqual(custody.active_owned(session), [{'identity':CHILD,'role':'vr'}])
        edge, = session.state['vrProcessCustody']['retainedParentEdges']
        self.assertEqual(edge['parentExitFiletime'], EXIT)
        self.assertEqual(edge['parentPidAtDiscovery'],ROOT['pid'])
        self.assertEqual(edge['child'],CHILD)
        capture = session._vr_exit_captures[custody._key(ROOT)]
        custody.release_original_root(session)
        capture.close.assert_called_once()
        self.assertIsNone(custody._original_exit(session))


    def test_root_may_exit_between_original_live_plan_and_commit(self):
        for actual_lookup in (None, ROOT):
            with self.subTest(lookup=actual_lookup):
                session = recovery_session(retired=False)
                custody._persist(session,[certificate()],{120:CHILD,110:actual_lookup}.get,
                                 process_inventory=lambda: [CHILD_ROW])
                self.assertEqual(session.state['vrProcessCustody']['members'][-1]['origin'],
                                 custody.RETAINED_PARENT)


    def test_committing_historical_edge_requires_fresh_parentage_and_same_exit_time(self):
        scenarios = ([{**CHILD_ROW,'parent':99}], [CHILD_ROW, {'pid':110,'parent':1,'name':'vrstartup.exe'}],
                     [{'pid':120,'parent':110,'name':'vrserver.exe'}])
        for rows in scenarios:
            with self.subTest(rows=rows), self.assertRaises(custody.Refused):
                session = recovery_session(retired=True)
                custody._persist(session,[certificate(custody.RETAINED_PARENT)],{120:CHILD}.get,
                                 process_inventory=lambda: rows)
                self.assertEqual(len(session.state['owned']),1)
        session = recovery_session(retired=True)
        capture = session._vr_exit_captures[custody._key(ROOT)]
        capture.exact_exit_filetime.side_effect = [EXIT, EXIT+1]
        with self.assertRaises(custody.Refused):
            custody._persist(session,[certificate(custody.RETAINED_PARENT)],{120:CHILD}.get,
                             process_inventory=lambda: [CHILD_ROW])


if __name__ == '__main__':
    unittest.main()
