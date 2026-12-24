"""Standing queue authority across versions and without launching any game."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier
import unittest

import polygon as mod
import standing_launch
import test_subject_contract as subject_fixtures


class StandingLaunchTests(unittest.TestCase):
    setUp = subject_fixtures.SeparationTests.setUp
    qualify = subject_fixtures.SeparationTests.qualify

    def policy(self, name="first-enable", enabled=True):
        directory = self.p.local / "owner-authority"
        directory.mkdir(exist_ok=True)
        quote = "I authorize the standing queue" if enabled else "Disable standing launches"
        evidence = directory / (name + ".txt")
        evidence.write_text(quote, encoding="utf8")
        path = directory / (name + ".json")
        mod.write(path, {"schemaVersion": 1, "id": name, "enabled": enabled, "ownerAuthorization": {
            "path": evidence.name, "sha256": mod.digest(evidence), "quote": quote,
            "threadId": "owner-thread", "messageId": name, "verifiedBy": "operator",
        }})
        return path

    def submit(self, job):
        self.order["id"] = job
        return subject_fixtures.SeparationTests.submit(self)

    def old_writer_submit(self, job):
        # The old 2726034 producer writes the same row and queue event inside one
        # transaction and knows nothing about the new standing policy table.
        order = {**self.order, "id": job}
        with self.p.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES(?,?,?,?,?,?,?)",
                        (job, order['mode'], order['subject'], order['sourceChat'], 'queued',
                         mod.time.time(), json.dumps(order, ensure_ascii=False, sort_keys=True)))
            self.p.event(con, job, 'queued')
        return order

    def test_old_writer_and_future_only_activation(self):
        original = self.old_writer_submit("old-order")
        self.assertEqual(self.p.standing_launch_status()['status'], 'unconfigured')
        self.assertIsNone(self.p.claim(standing_only=True))
        approval = self.policy()
        schema = "SELECT type,name,sql FROM sqlite_schema ORDER BY type,name"
        with self.p.connect() as con:
            before = [tuple(row) for row in con.execute(schema)]
        self.assertTrue(standing_launch.set_policy(self.p, approval, True)['enabled'])
        current = self.old_writer_submit("new-order")
        with self.p.connect() as con:
            self.assertEqual(before, [tuple(row) for row in con.execute(schema)])
        self.assertTrue(standing_launch.set_policy(self.p, approval, True)['duplicate'])
        board = {row['id']: row for row in self.p.board()}
        self.assertTrue(board['old-order']['awaitingOwnerStart'])
        self.assertFalse(board['new-order']['awaitingOwnerStart'])
        self.assertIsNone(self.p.claim(standing_only=True, expected_order='old-order'))
        self.assertIsNone(self.p.claim())
        self.assertIsNone(self.p.claim_shared())
        with self.assertRaisesRegex(ValueError, 'manual batch start'):
            self.p.check_launch_authorization(current)
        self.assertEqual(self.p.claim(standing_only=True, expected_order='new-order')['id'], 'new-order')
        self.p.check_launch_authorization(current, standing=True)
        with self.assertRaisesRegex(ValueError, 'manual batch start'):
            self.p.check_launch_authorization(original, standing=True)
        self.assertEqual(self.p.get('old-order')['status'], 'queued')

    def test_disable_and_new_policy_generation_do_not_awaken_old_orders(self):
        approval = self.policy()
        standing_launch.set_policy(self.p, approval, True)
        original = self.submit('before-revocation')
        standing_launch.set_policy(self.p, self.policy('revoke', False), False)
        self.assertFalse(standing_launch.set_policy(self.p, approval, True)['enabled'])
        with self.assertRaisesRegex(ValueError, 'valid standing authorization'):
            self.p.check_launch_authorization(original, standing=True)
        self.submit('while-disabled')
        standing_launch.set_policy(self.p, self.policy('second-enable'), True)
        self.assertIsNone(self.p.claim(standing_only=True))
        current = self.submit('after-reactivation')
        self.assertEqual(self.p.claim(standing_only=True)['id'], current['id'])

    def test_tampered_evidence_and_external_approval_fail_closed(self):
        approval = self.policy()
        with self.assertRaisesRegex(ValueError, 'under Polygon local owner-authority'):
            standing_launch.set_policy(self.p, self.path, True)
        standing_launch.set_policy(self.p, approval, True)
        current = self.submit('pending-order')
        approval.with_suffix('.txt').write_text('evidence changed', encoding='utf8')
        self.assertEqual(self.p.standing_launch_status()['status'], 'evidence-unverified')
        self.assertIsNone(self.p.claim(standing_only=True))
        with self.assertRaisesRegex(ValueError, 'valid standing authorization'):
            self.p.check_launch_authorization(current, standing=True)
        self.assertEqual(self.p.get(current['id'])['status'], 'queued')

    def test_fifo_and_single_sqlite_active_owner_under_parallel_claims(self):
        standing_launch.set_policy(self.p, self.policy(), True)
        first = self.submit('order-z'); second = self.submit('order-a')
        other = mod.Polygon(self.root)
        starting = Barrier(2)

        def claim(polygon):
            starting.wait(timeout=2)
            return polygon.claim(standing_only=True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, [self.p, other]))
        self.assertEqual([row['id'] for row in results if row], [first['id']])
        self.assertEqual(self.p.get(second['id'])['status'], 'queued')
        self.assertIsNone(other.claim(standing_only=True))
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET status='recorded' WHERE id=?", (first['id'],))
        self.assertEqual(other.claim(standing_only=True)['id'], second['id'])

    def test_standing_claim_yields_to_existing_manual_batch_or_pipeline_hold(self):
        prior = self.submit('manual-order')
        approval = self.policy()
        release = mod.read(approval)
        release.pop('enabled')
        release['id'] = 'old-batch'
        release['orderIds'] = [prior['id']]
        release['ownerAuthorization']['path'] = str(approval.with_suffix('.txt'))
        manual = self.root / 'batch.json'
        mod.write(manual, release)
        self.p.release_batch(manual)
        standing_launch.set_policy(self.p, approval, True)
        after = self.submit('standing-order')
        self.assertIsNone(self.p.claim(standing_only=True))
        self.assertEqual(self.p.claim()['id'], prior['id'])
        self.p.hold_pipeline('needs-recovery', 'Another owner still controls the bench')
        with self.p.connect() as con:
            con.execute("UPDATE jobs SET status='recorded' WHERE id=?", (prior['id'],))
        self.assertIsNone(self.p.claim(standing_only=True))
        self.assertEqual(self.p.get(after['id'])['status'], 'queued')

    def test_preflight_wait_is_exact_prefix_and_preserves_older_job(self):
        standing_launch.set_policy(self.p, self.policy(), True)
        self.submit('first')
        self.submit('second')
        self.assertIsNone(self.p.claim(standing_only=True, expected_order='second'))
        self.assertIsNone(self.p.claim(standing_only=True, expected_order='second', preflight_waiting=('stale',)))
        self.assertEqual(self.p.claim(standing_only=True, expected_order='second', preflight_waiting=('first',))['id'],
                         'second')
        self.assertEqual(self.p.get('first')['status'], 'queued')

    def test_expired_batch_and_revoked_evidence_do_not_block_standing_work(self):
        prior = self.submit('manual-order')
        enable = self.policy()
        expired = self.policy('finite-owner-evidence')
        release = mod.read(expired)
        release.pop('enabled')
        release['id'] = 'finite-batch'
        release['orderIds'] = [prior['id']]
        release['ownerAuthorization']['path'] = str(expired.with_suffix('.txt'))
        release['deadlineUtc'] = mod.time.time() + 300
        manual = self.root / 'batch.json'
        mod.write(manual, release)
        self.p.release_batch(manual)
        standing_launch.set_policy(self.p, enable, True)
        current = self.submit('standing-order')
        self.assertIsNone(self.p.claim(standing_only=True))
        expired.with_suffix('.txt').write_text('revoked', encoding='utf8')
        self.assertEqual(self.p.claim(standing_only=True)['id'], current['id'])
        self.assertEqual(self.p.get(prior['id'])['status'], 'queued')

    def test_explicit_group_neither_borrows_authority_nor_blocks_ready_solo(self):
        standing_launch.set_policy(self.p, self.policy(), True)
        first = self.submit('group-first'); second = self.submit('group-second')
        request = self.root / 'group.json'
        mod.write(request, {'schemaVersion': 1, 'id': 'planned-group', 'orderIds': [first['id'], second['id']],
                            'compatibility': {'stateIndependent': True, 'verifiedBy': 'fixture', 'reason': 'Independent'}})
        self.p.register_session(request)
        solo = self.submit('solo-ready')
        self.assertEqual(self.p.claim(standing_only=True)['id'], solo['id'])
        board = {row['id']: row for row in self.p.board()}
        self.assertTrue(board[first['id']]['awaitingOwnerStart'])
        self.assertTrue(board[second['id']]['awaitingOwnerStart'])
