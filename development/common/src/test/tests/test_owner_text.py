"""Test owner-text against a real paired SQLite channel and modeled console."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import unittest
from unittest.mock import patch

import test_owner_attach as attach_fixture
from skyrim_autotest import cli, owner_text
from skyrim_autotest.command_bus import CommandBus


class Terminal(io.StringIO):
    encoding = 'utf-8'

    def __init__(self, *, tty=True, failure=None, before_write=None):
        super().__init__()
        self.tty = tty
        self.failure = failure
        self.before_write = before_write
        self.writes = []
        self.flushes = 0

    def isatty(self):
        return self.tty

    def write(self, value):
        if self.before_write is not None:
            self.before_write()
        self.writes.append(value)
        if self.failure == 'short-write':
            return super().write(value[:4])
        return super().write(value)

    def flush(self):
        self.flushes += 1
        if self.failure == 'flush':
            raise OSError('Modeled terminal flush failure')
        super().flush()


class OwnerTextTests(unittest.TestCase):
    def setUp(self):
        self.hold = attach_fixture.OwnerAttachTests()
        self.addCleanup(self.hold.doCleanups)
        self.hold.setUp()
        self.bus = self.hold.bus
        self.binding = self.hold.ingress['binding']
        self.player = self.hold.player
        self.directory = self.hold.root / 'text-receipts'

    def command(self, arguments, terminal=None, *, public=False):
        terminal = terminal if terminal is not None else Terminal()
        stdout = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(terminal):
            if public:
                code = cli.main(['owner-text', *arguments])
            else:
                code = owner_text.main(arguments)
        return code, json.loads(stdout.getvalue()), terminal

    def submit(self, event, *, text=None, path=None, public=False):
        text_arg = ['--text', text] if path is None else ['--text-file', str(path)]
        return self.command(['submit', '--run-directory', str(self.hold.directory), '--source-event-id', event,
                             *text_arg], public=public)

    def receive(self, command_id, terminal=None, *, public=False):
        return self.command(['receive', '--run-directory', str(self.hold.directory), '--command-id', command_id,
                             '--receipt-directory', str(self.directory)], terminal, public=public)

    def queue_response(self, event, text, *, unlinked=False, observed=True):
        self.bus.submit(self.player, self.hold.ingress['textSourceId'], event, 'text', 'Где находится игрок?')
        owner = self.bus.next(self.player, self.binding)['command']
        owner_claim = (self.player, owner['id'], owner['claimId'], self.binding)
        self.bus.delivered(*owner_claim)
        self.bus.route_action(*owner_claim, {'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect',
                                             'args': {'kind': 'scene'}, 'timeoutSeconds': 5})
        executor = self.hold.executor
        executor_binding = self.hold.executor_binding
        action = self.bus.next(executor, executor_binding)['command']
        action_claim = (executor, action['id'], action['claimId'], executor_binding)
        self.bus.delivered(*action_claim)
        self.bus.complete(*action_claim, {'outcome': 'scene-observed'},
                          observed_channel=self.bus.identity() if observed else None)
        generic = linked = None
        if unlinked:
            generic = self.bus.respond(*owner_claim, 'legacy.' + event, 'Непривязанный ответ')['item']['id']
        if observed:
            linked = self.bus.reply_action(*owner_claim, 'response', text)['item']['id']
        self.bus.complete(*owner_claim, {'outcome': 'handled'})
        return owner['id'], action['id'], linked, generic

    def response_status(self, command_id):
        reply, = self.bus.action_status(self.player, command_id, self.binding)['replies']
        return reply

    def test_submit_pins_text_file_bytes_and_duplicate_id_without_echo(self):
        path = self.hold.root / 'typed-request.txt'
        message = 'Где игрок?\r\nПроверь сцену.'
        path.write_bytes(message.encode('utf-8'))
        code, first, terminal = self.submit('manual-text-1', path=path, public=True)
        self.assertEqual(code, 0)
        self.assertEqual(first, {'status': 'queued', 'runId': self.hold.run_id, 'sessionId': self.player,
                                 'commandId': first['commandId'], 'duplicate': False})
        self.assertFalse(terminal.writes)
        code, duplicate, _ = self.submit('manual-text-1', path=path)
        self.assertEqual(code, 0)
        self.assertEqual(duplicate, {**first, 'duplicate': True})
        path.write_bytes(message.replace('\r\n', '\n').encode('utf-8'))
        code, conflict, _ = self.submit('manual-text-1', path=path)
        self.assertEqual(code, 2)
        self.assertNotIn('Проверь сцену.', json.dumps(conflict, ensure_ascii=False))
        queued = self.bus.next(self.player, self.binding)['command']
        self.assertEqual((queued['text'], queued['id'], queued['sourceId']),
                         (message, first['commandId'], self.hold.ingress['textSourceId']))
        self.assertEqual(self.bus.status(self.player)['commands'], {'claimed': 1})

    def test_submit_closing_pair_cannot_enqueue_after_attachment(self):
        original = CommandBus.submit
        identity = self.bus.identity()

        def close_then_submit(bus, *args, **kwargs):
            self.bus.close_interactive_route(self.hold.executor, self.hold.executor_binding, identity)
            self.assertEqual(kwargs['expectedChannel'], identity)
            self.assertEqual(kwargs['expectedBinding'], self.binding)
            return original(bus, *args, **kwargs)

        with patch.object(CommandBus, 'submit', new=close_then_submit):
            code, result, _ = self.submit('new-source-event', text='Новая команда')
        self.assertEqual(code, 2)
        self.assertNotEqual(result['status'], 'queued')
        self.assertEqual(self.bus.status(self.player)['commands'], {})

    def test_receive_exact_command_leaves_other_and_unlinked_heads_pending(self):
        first, _, _, _ = self.queue_response('first', 'Первый ответ')
        command, action, outbox, generic = self.queue_response('second', 'Второй ответ', unlinked=True)
        intent = self.directory / f'{outbox}.intent.json'
        receipt = self.directory / f'{outbox}.receipt.json'

        def before_write():
            self.assertTrue(intent.is_file())
            self.assertFalse(receipt.exists())

        code, result, terminal = self.receive(command, Terminal(before_write=before_write), public=True)
        self.assertEqual(code, 0)
        self.assertEqual(result['status'], 'displayed')
        self.assertEqual(len(terminal.writes), 1)
        self.assertEqual(terminal.flushes, 1)
        self.assertIn('Второй ответ', terminal.getvalue())
        self.assertNotIn('Первый ответ', terminal.getvalue())
        self.assertNotIn('Непривязанный ответ', terminal.getvalue())
        raw = receipt.read_bytes()
        proof = json.loads(raw)
        self.assertEqual(proof['provider'], 'owner-terminal')
        self.assertEqual(proof['commandId'], command)
        self.assertEqual(proof['actionId'], action)
        self.assertEqual(proof['outboxId'], outbox)
        self.assertEqual(proof['ownerRead'], 'unconfirmed')
        self.assertEqual(proof['terminal']['status'], 'terminal-write-flushed')
        self.assertEqual(proof['terminal']['characterCount'], len(terminal.getvalue()))
        self.assertEqual(proof['textSha256'], hashlib.sha256('Второй ответ'.encode()).hexdigest())
        self.assertEqual(proof['renderedTextSha256'], hashlib.sha256(terminal.getvalue().encode()).hexdigest())
        self.assertNotIn('Второй ответ'.encode(), raw)
        expected = self.response_status(command)['receipt']
        self.assertEqual(expected, {'outboxId': outbox, 'commandId': command, 'binding': self.binding,
                                    'receiptRef': result['receiptRef']})
        self.assertEqual(self.response_status(first)['state'], 'pending')
        self.assertCountEqual(self.bus.status(self.player)['outbox'], [
            {'channel': 'response', 'state': 'completed', 'count': 1},
            {'channel': 'response', 'state': 'pending', 'count': 2},
        ])
        self.assertIsNotNone(generic)
        code, replay, second_terminal = self.receive(command)
        self.assertEqual(code, 0)
        self.assertEqual(replay['status'], 'already-delivered')
        self.assertEqual(replay['receiptRef'], result['receiptRef'])
        self.assertFalse(second_terminal.writes)
        self.assertEqual(receipt.read_bytes(), raw)

    def test_receive_renders_literal_cyrillic_without_raw_terminal_controls(self):
        message = 'Привет\rМир\t!\nстрока\x7f\x9b\u202eabc\u2028конец\u2029'
        command, _, outbox, _ = self.queue_response('controls', message)
        code, result, terminal = self.receive(command)
        self.assertEqual((code, result['status']), (0, 'displayed'))
        display = terminal.getvalue()
        self.assertIn('Привет', display)
        self.assertIn('Мир', display)
        for character in '\r\t\x7f\x9b\u202e\u2028\u2029':
            self.assertNotIn(character, display)
        self.assertIn('Reply', display)
        self.assertTrue(all(line.startswith('  ') for line in display.splitlines()[1:] if line))
        proof = json.loads((self.directory / f'{outbox}.receipt.json').read_bytes())
        self.assertEqual(proof['textSha256'], hashlib.sha256(message.encode()).hexdigest())
        self.assertEqual(proof['renderedTextSha256'], hashlib.sha256(display.encode()).hexdigest())

    def test_receive_refuses_redirected_terminal_before_claim(self):
        command, _, _, _ = self.queue_response('redirected', 'Владелец не у терминала')
        code, result, terminal = self.receive(command, Terminal(tty=False))
        self.assertEqual(code, 2)
        self.assertIn(result['status'], ('blocked', 'unavailable'))
        self.assertFalse(terminal.writes)
        self.assertEqual(self.response_status(command)['state'], 'pending')
        self.assertFalse(list(self.directory.glob('*.json')))

    def test_receive_unobserved_action_does_not_claim_generic_output(self):
        command, _, _, generic = self.queue_response('unobserved', '', unlinked=True, observed=False)
        _, result, terminal = self.receive(command)
        self.assertNotIn(result['status'], ('displayed', 'already-delivered'))
        self.assertFalse(terminal.writes)
        self.assertFalse(list(self.directory.glob('*.json')))
        received = self.bus.status(self.player)['outbox']
        self.assertEqual(received, [{'channel': 'response', 'state': 'pending', 'count': 1}])
        self.assertIsNotNone(generic)

    def test_receive_closing_pair_is_refused_inside_exact_claim(self):
        command, _, _, _ = self.queue_response('closing', 'Этот ответ не должен появиться')
        original = CommandBus.claim_linked_response
        identity = self.bus.identity()

        def close_then_claim(bus, *args, **kwargs):
            self.bus.close_interactive_route(self.hold.executor, self.hold.executor_binding, identity)
            return original(bus, *args, **kwargs)

        with patch.object(CommandBus, 'claim_linked_response', new=close_then_claim):
            code, result, terminal = self.receive(command)
        self.assertEqual(code, 2)
        self.assertIn(result['status'], ('blocked', 'unavailable'))
        self.assertFalse(terminal.writes)
        self.assertEqual(self.response_status(command)['state'], 'pending')

    def assert_uncertain_output(self, failure):
        command, _, outbox, _ = self.queue_response(failure, 'Ответ с неуверенной доставкой')
        code, result, terminal = self.receive(command, Terminal(failure=failure))
        self.assertEqual((code, result['status']), (2, 'uncertain'))
        self.assertEqual(len(terminal.writes), 1)
        intent = self.directory / f'{outbox}.intent.json'
        receipt = self.directory / f'{outbox}.receipt.json'
        original = intent.read_bytes()
        self.assertFalse(receipt.exists())
        self.assertEqual(self.response_status(command)['state'], 'uncertain')
        self.bus.outbox_reconcile(self.player, outbox, 'not_delivered', 'fixture simulates a forced retry')
        code, repeated, replay = self.receive(command)
        self.assertEqual(code, 2)
        self.assertNotIn(repeated['status'], ('displayed', 'already-delivered'))
        self.assertFalse(replay.writes)
        self.assertEqual(intent.read_bytes(), original)
        self.assertFalse(receipt.exists())

    def test_partial_write_never_replays(self):
        self.assert_uncertain_output('short-write')

    def test_flush_error_never_replays(self):
        self.assert_uncertain_output('flush')


if __name__ == '__main__':
    unittest.main()
