import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from skyrim_autotest.assisted_capture import capture, image_info


def bmp():
    return (b'BM' + struct.pack('<IHHI', 58, 0, 0, 54)
            + struct.pack('<IiiHHIIiiII', 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0)
            + b'\x12\x34\x56\x00')


def png():
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\x00\x12\x34\x56')) + chunk(b'IEND', b''))


class AssistedCaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.game = self.root / 'game'
        self.game.mkdir()
        self.stock = self.game / 'ScreenShot0.png'
        self.stock.write_bytes(b'old stock screenshot')
        self.output = self.root / 'captures'
        self.events = []

    def guard(self):
        self.events.append('guard')

    def say(self, text):
        self.events.append(('countdown', text))

    def produce(self, body):
        folder = Path(body['outDir']) / body['recording'] / body['variant']
        folder.mkdir(parents=True)
        file = folder / (body['checkpointId'] + '.png')
        file.write_bytes(png())
        return dict(ok=True, file=file.name, provider=body['kind'], checkpointId=body['checkpointId'],
                    path=str(file), realPath=str(file), bytes=file.stat().st_size,
                    degraded=['uiIncluded'], inconclusive=True)

    def take(self, shot=None, *, providers=('renderer',), provider=None, guard=None, say=None, folder=None):
        def endpoint(body):
            if body == {'kind': 'providers'}:
                self.events.append('discovery')
                return {'providers': list(providers)}
            self.events.append(('capture', body))
            return (shot or self.produce)(body)
        return capture(folder or self.output, 'voice-1', guard or self.guard, endpoint, say or self.say,
                       game_root=self.game, provider=provider)

    def test_countdown_before_single_named_capture_and_actual_png_verified(self):
        result = self.take(providers=('renderer', 'renderer.native'))
        self.assertEqual([e[0] if isinstance(e, tuple) else e for e in self.events],
                         ['guard', 'discovery', 'countdown', 'guard', 'capture', 'guard'])
        body = self.events[4][1]
        self.assertEqual(body['kind'], 'renderer')
        self.assertIs(body['allowNative'], False)
        self.assertTrue(result['captureFileVerified'])
        self.assertFalse(result['visualContentVerified'])
        self.assertEqual(result['providerReceipt']['degraded'], ['uiIncluded'])
        self.assertEqual(Path(result['image']).read_bytes(), png())
        self.assertEqual(self.stock.read_bytes(), b'old stock screenshot')

    def test_explicit_registered_choice_resolves_ambiguity(self):
        result = self.take(providers=('renderer', 'another'), provider='another')
        self.assertEqual(result['providerReceipt']['provider'], 'another')

    def test_no_eligible_renderer_or_ambiguous_renderer_never_dispatches(self):
        for providers in ((), ('renderer.native',), ('native',), ('renderer', 'another')):
            with self.subTest(providers=providers), self.assertRaisesRegex(ValueError, 'needs one named'):
                self.take(providers=providers, folder=self.output / str(len(self.events)))
        self.assertNotIn('countdown', self.events)
        self.assertFalse(any(isinstance(event, tuple) for event in self.events))
        self.assertEqual(self.stock.read_bytes(), b'old stock screenshot')

    def test_missing_explicit_provider_never_dispatches(self):
        with self.assertRaisesRegex(ValueError, 'not registered'):
            self.take(provider='unavailable')
        self.assertEqual(self.events, ['guard', 'discovery'])

    def test_reserved_provider_and_game_root_rejected_before_discovery(self):
        with self.assertRaisesRegex(ValueError, 'named DevBench renderer'):
            self.take(provider='native')
        with self.assertRaisesRegex(ValueError, 'outside the game directory'):
            self.take(folder=self.game / 'nested')
        self.assertEqual(self.events, [])

    def test_ok_receipt_missing_file_is_failure_not_virtual_path_fallback(self):
        def missing(body):
            file = Path(body['outDir']) / 'assisted' / 'manual' / 'voice-1.png'
            return dict(ok=True, provider='renderer', checkpointId='voice-1',
                        path=str(file), file=file.name, bytes=10)
        with self.assertRaises(ValueError):
            self.take(missing)
        result = json.loads((self.output / 'voice-1/capture-receipt.json').read_text())
        self.assertFalse(result['captureFileVerified'])

    def test_deceptive_native_or_mismatched_receipt_not_accepted(self):
        variants = (
            {'provider': 'native'}, {'sourcePath': str(self.stock)}, {'degraded': ['nativeFallback']},
            {'provider': 'another'}, {'checkpointId': 'voice-2'}, {'file': '../voice-1.png'},
            {'path': str(self.stock)}, {'realPath': str(self.stock)}, {'bytes': 100}, {'bytes': True},
        )
        for number, fields in enumerate(variants):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.take(lambda body: self.produce(body) | fields, folder=self.output / str(number))
            self.assertEqual(self.stock.read_bytes(), b'old stock screenshot')

    def test_duplicate_uncertain_request_does_not_retry(self):
        def failed(body):
            raise TimeoutError('unknown capture outcome')
        with self.assertRaises(TimeoutError):
            self.take(failed)
        with self.assertRaises(FileExistsError):
            self.take()
        self.assertEqual(sum(event[0] == 'capture' for event in self.events if isinstance(event, tuple)), 1)

    def test_voice_or_identity_failure_never_captures(self):
        def failed(*args):
            raise RuntimeError('unavailable')
        with self.assertRaises(RuntimeError):
            self.take(say=failed)
        with self.assertRaises(RuntimeError):
            self.take(guard=failed, folder=self.output / 'identity')
        self.assertFalse(any(isinstance(event, tuple) for event in self.events))

    def test_corrupt_and_truncated_images_rejected(self):
        for data in (b'', bmp()[:-1], png()[:-5] + b'xxxxx'):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                image_info(data)
        self.assertEqual(image_info(png())['format'], 'png')
        self.assertEqual(image_info(bmp())['height'], 1)


if __name__ == '__main__':
    unittest.main()
