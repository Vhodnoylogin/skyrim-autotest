import copy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import hardware, vr_control
from skyrim_autotest.runner import Blocked


OWNER = 'a' * 32
COMMAND = 'b' * 32
NEUTRAL = 'c' * 32
FRAME = hardware.neutral()


def receipt(command=COMMAND, *, owner=OWNER, sequence=11, published=10_000, acknowledged=False):
    publication = {'version': 2, 'owner': owner, 'command': command, 'sequence': sequence,
                   'publishedTickMs': published, 'expiresTickMs': published + 4_000}
    result = {'publication': publication, 'acknowledgedByDriver': acknowledged, 'published': True,
              'controlsNeutral': True, 'released': command == NEUTRAL,
              'gameConsumptionProven': False, 'protocolVersion': 2}
    if acknowledged:
        result.update(command=command, sequence=sequence, acknowledgedTickMs=published + 1,
                      rolesUpdated=7, errorRoles=0, expired=False, driverInstance='vrserver-instance')
    return result


class Clock:
    def __init__(self):
        self.elapsed = 0

    def monotonic(self):
        return 10 + self.elapsed

    def tick_ms(self):
        return 10_000 + round(self.elapsed * 1000)

    def sleep(self, seconds):
        self.elapsed += seconds


class ControllerTransitions(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.enterContext(patch.object(vr_control, 'time', self.clock))
        self.enterContext(patch.object(vr_control.hardware, 'tick_ms', self.clock.tick_ms))
        self.session = Mock()
        self.calls = []
        self.responses = {}
        self.session.tool.side_effect = self.respond

    def respond(self, tool, args):
        self.assertEqual('driver', tool)
        self.calls.append(copy.deepcopy(args))
        responses = self.responses[args['action']]
        response = responses.pop(0) if len(responses) > 1 else responses[0]
        if isinstance(response, Exception):
            raise response
        return copy.deepcopy(response)

    def test_pending_publication_accepts_new_heartbeat_for_same_command(self):
        first = receipt()
        renewal = receipt(sequence=12, published=10_020, acknowledged=True)
        self.responses.update(publish=[first], status=[renewal])
        observed = vr_control.Control(self.session).publish(FRAME, 4)
        self.assertEqual(first['publication'], observed['initialPublication'])
        self.assertEqual(renewal['publication'], observed['acknowledgedPublication'])
        self.assertEqual(renewal, observed['driverReceipt'])
        self.assertEqual(['publish', 'status'], [call['action'] for call in self.calls])

    def test_replaced_command_or_owner_never_qualifies_pending_publication(self):
        for changed in (receipt(NEUTRAL, acknowledged=True), receipt(owner='d' * 32, acknowledged=True)):
            with self.subTest(publication=changed['publication']):
                self.responses.update(publish=[receipt()], status=[changed])
                with self.assertRaisesRegex(Blocked, 'command was replaced'):
                    vr_control.Control(self.session).publish(FRAME, 4)

    def test_partial_roles_and_receipt_sequence_mismatch_do_not_confirm(self):
        for change in ({'rolesUpdated': 3}, {'sequence': 10}):
            with self.subTest(change=change):
                ack = receipt(acknowledged=True)
                ack.update(change)
                self.responses.update(publish=[receipt()], status=[ack])
                with self.assertRaisesRegex(Blocked, 'no complete driver acknowledgement'):
                    vr_control.Control(self.session).publish(FRAME, 4)

    def test_release_is_attempted_once_after_uncertain_publish(self):
        primary = TimeoutError('publication transport lost the response')
        self.responses.update(publish=[primary], release=[receipt(NEUTRAL, sequence=12, acknowledged=True)])
        with self.assertRaises(TimeoutError) as error:
            with vr_control.Control(self.session).scope() as controller:
                controller.publish(FRAME, 4)
        self.assertIs(primary, error.exception)
        self.assertEqual(['publish', 'release'], [call['action'] for call in self.calls])
        self.session.log.assert_called_once()
        self.assertEqual('release', self.session.log.call_args.kwargs['action'])

    def test_failed_neutral_release_preserves_primary_error(self):
        primary = TimeoutError('publication transport lost the response')
        self.responses.update(publish=[primary], release=[RuntimeError('neutral transmission failed')])
        with self.assertRaises(TimeoutError) as error:
            with vr_control.Control(self.session).scope() as controller:
                controller.publish(FRAME, 4)
        self.assertIs(primary, error.exception)
        self.assertEqual(['publish', 'release'], [call['action'] for call in self.calls])
        self.assertIn('neutral transmission failed', error.exception.__notes__[0])
        self.session.log.assert_called_once_with('vr-controller-release-unverified',
                                                 reason='neutral transmission failed')

    def test_confirm_current_uses_the_original_command_and_rejects_replacement(self):
        self.responses.update(publish=[receipt(acknowledged=True)],
                              status=[receipt(NEUTRAL, sequence=12, acknowledged=True)])
        controller = vr_control.Control(self.session)
        controller.publish(FRAME, 4)
        with self.assertRaisesRegex(Blocked, 'command was replaced'):
            controller.confirm_current()
        self.assertEqual(['publish', 'status'], [call['action'] for call in self.calls])

    def test_release_ack_must_be_for_a_new_neutral_command_under_the_same_owner(self):
        for replacement in (receipt(NEUTRAL, owner='d' * 32, sequence=12, acknowledged=True),
                            receipt(NEUTRAL, sequence=10, acknowledged=True),
                            {**receipt(NEUTRAL, sequence=12, acknowledged=True), 'controlsNeutral': False}):
            with self.subTest(replacement=replacement):
                self.responses.update(publish=[receipt(acknowledged=True)], release=[replacement])
                with self.assertRaises(Blocked):
                    with vr_control.Control(self.session).scope() as controller:
                        controller.publish(FRAME, 4)
