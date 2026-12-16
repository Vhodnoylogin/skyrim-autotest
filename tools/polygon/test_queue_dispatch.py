import json
from contextlib import nullcontext
import unittest
from unittest.mock import Mock

from queue_dispatch import dispatch_standing


class StandingDispatchTest(unittest.TestCase):
    def setUp(self):
        self.polygon = Mock()
        self.polygon.connect.return_value = nullcontext(object())
        self.polygon.standing_launch_status.return_value = {'enabled': True}
        self.order = {'schemaVersion': 2, 'id': 'first-order'}
        self.row = {'id': self.order['id'], 'request': json.dumps(self.order)}
        self.polygon.queue_candidates.return_value = iter([self.row])
        self.polygon.environment_idle.return_value = True
        self.polygon.claim.return_value = self.row
        self.polygon.execute_claimed.return_value = {'status': 'passed'}

    def test_busy_game_waits_without_claiming(self):
        self.polygon.environment_idle.return_value = False
        self.assertEqual(dispatch_standing(self.polygon)['code'], 'game-busy')
        self.polygon.claim.assert_not_called()
        self.polygon.execute_claimed.assert_not_called()

    def test_unqualified_platform_waits_without_claiming(self):
        self.polygon.preview_standing_platform.side_effect = ValueError('missing platform evidence')
        self.assertEqual(dispatch_standing(self.polygon)['code'], 'preflight')
        self.polygon.claim.assert_not_called()

    def test_exact_expected_order_is_dispatched_with_standing_fence(self):
        self.assertEqual(dispatch_standing(self.polygon)['status'], 'passed')
        self.polygon.claim.assert_called_once_with(standing_only=True, expected_order='first-order',
                                                  preflight_waiting=())
        self.polygon.execute_claimed.assert_called_once_with(self.row, standing=True)

    def test_concurrent_claim_or_reservation_waits(self):
        self.polygon.claim.return_value = None
        self.assertEqual(dispatch_standing(self.polygon)['code'], 'queue-owner')
        self.polygon.execute_claimed.assert_not_called()

    def test_unqualified_edition_does_not_block_a_ready_later_order(self):
        next_row = {'id': 'second-order', 'request': '{"id":"second-order"}'}
        self.polygon.queue_candidates.return_value = iter([self.row, next_row])
        self.polygon.preview_standing_platform.side_effect = [ValueError('unqualified'), None]
        self.polygon.claim.return_value = next_row
        self.assertEqual(dispatch_standing(self.polygon)['status'], 'passed')
        self.polygon.claim.assert_called_once_with(standing_only=True, expected_order='second-order',
                                                  preflight_waiting=('first-order',))

    def test_preflight_only_after_policy_and_queue_exist(self):
        self.polygon.standing_launch_status.return_value = {'enabled': False}
        self.assertEqual(dispatch_standing(self.polygon)['status'], 'disabled')
        self.polygon.queue_candidates.assert_not_called()
        self.polygon.standing_launch_status.return_value = {'enabled': True}
        self.polygon.queue_candidates.return_value = iter([])
        self.assertEqual(dispatch_standing(self.polygon)['status'], 'idle')
        self.polygon.environment_idle.assert_not_called()
