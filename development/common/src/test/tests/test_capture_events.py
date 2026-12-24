"""Offline original-image proof with the exact DevBench event shape."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from skyrim_autotest import capture_artifact, capture_events


def event(sequence, topic, data):
    return {'seq': sequence, 'topic': topic, 'data': data}


class CaptureEventsTests(unittest.TestCase):
    def setUp(self):
        self.intent = {'checkpointId': 'p1', 'runId': 17, 'cursor': 77, 'port': 9000,
                       'game': {'pid': 41, 'birth': 100}, 'worldGeneration': 2, 'expectedCellFormID': 0x32AE7,
                       'transitionKey': 'initialWorldTransition'}
        self.image = {'width': 1920, 'height': 1080}
        self.ready = {'requestId': 'p1#17#0', 'ok': True, 'uiExcluded': True, 'renderFrame': 420, **self.image}
        self.receipt = {'requestId': self.ready['requestId'], 'readyBy': 'event', 'runId': 17,
                        'cellFormID': 0x32AE7, 'uiExcluded': True, 'frame': 100, **self.image}
        self.sequence = [event(78, 'capture.ready', self.ready), event(79, 'capture.saved', deepcopy(self.receipt))]

    def window(self, transition='initialWorldTransition'):
        state = {'game': self.intent['game'], 'port': 9000, 'ownedWorldGeneration': 2,
                 transition: {'cursor': 77}}

        def guard():
            state[transition]['cursor'] = self.sequence[-1]['seq']
            return deepcopy(self.sequence)

        return capture_events.finish(SimpleNamespace(s=SimpleNamespace(state=state), guard_world=guard), self.intent)

    def test_native_frame_and_readiness_are_from_the_provider_event(self):
        self.sequence.insert(0, event(77, 'capture.ready', {**self.ready, 'requestId': 'p1#16#8'}))
        self.intent['cursor'] -= 1
        result = capture_events.verify(self.intent, self.window(), self.receipt, self.image)
        self.assertEqual(result['renderFrame'], 420)
        self.assertEqual(result['readySequence'], 78)
        self.assertEqual(result['savedSequence'], 79)

    def test_request_serial_cell_and_native_poll_cannot_pass(self):
        changes = ({'requestId': 'p1#17#-1'}, {'runId': 18}, {'cellFormID': 1}, {'readyBy': 'poll'})
        for change in changes:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'owned request'):
                capture_events.verify(self.intent, self.window(), {**self.receipt, **change}, self.image)

    def test_no_exact_ordered_event_pair_means_no_capture_evidence(self):
        self.sequence[0] = event(78, 'capture.abandoned', self.ready)
        with self.assertRaisesRegex(ValueError, 'exactly one provider readiness'):
            capture_events.verify(self.intent, self.window(), self.receipt, self.image)
        self.sequence[0] = event(78, 'capture.ready', self.ready)
        self.sequence.append(event(80, 'capture.ready', self.ready))
        with self.assertRaisesRegex(ValueError, 'exactly one provider readiness'):
            capture_events.verify(self.intent, self.window(), self.receipt, self.image)

    def test_renderer_receipt_needs_frame_hud_and_exact_dimensions(self):
        for change in ({'renderFrame': True}, {'renderFrame': 0}, {'renderFrame': None},
                       {'uiExcluded': False}, {'width': 100}):
            self.sequence[0] = event(78, 'capture.ready', {**self.ready, **change})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'Renderer frame'):
                capture_events.verify(self.intent, self.window(), self.receipt, self.image)

    def test_optional_vr_provider_cannot_label_another_source_or_output_as_original(self):
        path = 'C:/run/original.png'
        receipt = {**self.receipt, 'provider': capture_events.VR_PNG_PROVIDER, 'path': path}
        self.sequence[1]['data'] = receipt
        ready = {**self.ready, 'imageSource': capture_events.VR_PNG_SOURCE, 'path': path}
        self.sequence[0]['data'] = ready
        result = capture_events.verify(self.intent, self.window(), receipt, self.image)
        self.assertEqual(result['imageSource'], capture_events.VR_PNG_SOURCE)
        for changed in ({'imageSource': None}, {'imageSource': 'headset-eye'},
                        {'path': 'C:/run/other.png'}, {'path': None}):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, 'pre-interface framebuffer'):
                self.sequence[0]['data'] = {**ready, **changed}
                capture_events.verify(self.intent, self.window(), receipt, self.image)

    def test_truncated_event_window_or_different_saved_receipt_refuses(self):
        original = self.sequence.pop(0)
        with self.assertRaisesRegex(ValueError, 'interval is incomplete'):
            self.window()
        self.sequence.insert(0, original)
        self.sequence[1]['data']['cellFormID'] = 9
        with self.assertRaisesRegex(ValueError, 'saved event'):
            capture_events.verify(self.intent, self.window(), self.receipt, self.image)

    def test_cell_event_or_different_owned_transition_refuses(self):
        with self.assertRaisesRegex(ValueError, 'crossed an owned world transition'):
            self.window('ownedLoadTransition')
        self.sequence.append(event(80, 'scene.cellLoaded', {'cell': 'QASmoke'}))
        with self.assertRaisesRegex(ValueError, 'interval includes a cell or world transition'):
            self.window()


class CaptureArtifactTests(unittest.TestCase):
    def test_original_read_is_bounded_and_can_refuse_external_or_linked_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            current = root / 'current'
            current.mkdir()
            original = current / 'shot.png'
            original.write_bytes(b'example bytes')
            self.assertEqual(capture_artifact.read(original, current), b'example bytes')
            with self.assertRaisesRegex(ValueError, 'owned directory'):
                capture_artifact.read(original, root / 'elsewhere')
            linked = current / 'different-name.png'
            linked.hardlink_to(original)
            with self.assertRaisesRegex(ValueError, 'single regular'):
                capture_artifact.read(original, current)
            linked.unlink()
            with original.open('wb') as stream:
                stream.truncate(capture_artifact.MAX_BYTES + 1)
            with self.assertRaisesRegex(ValueError, '32 MiB'):
                capture_artifact.read(original, current)
