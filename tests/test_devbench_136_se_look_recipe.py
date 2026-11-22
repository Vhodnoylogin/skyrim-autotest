from pathlib import Path
import unittest

from tools import apply_devbench_136_inventory_menu as inventory
from tools import devbench_136_se_look as look


class SEGameplayLookRecipeTests(unittest.TestCase):
    def patch_fixture(self, edits, name):
        original = b'\n'.join(before for before, _ in edits)
        dos = original.replace(b'\n', b'\r\n')
        result = inventory._patch(original, original, edits, name)
        self.assertEqual(result.replace(b'\n', b'\r\n'), inventory._patch(dos, original, edits, name))
        drift = original + b'\n// locally modified'
        with self.assertRaisesRegex(ValueError, 'differs from its exact input'):
            inventory._patch(drift, original, edits, name)
        return result

    def test_poll_scheduler_preserves_keyboard_default_and_admits_an_absolute_look_deadline(self):
        configured = self.patch_fixture((*inventory.KEYBOARD_EDITS, *look.KEYBOARD_EDITS), 'KeyboardInput.cpp')
        self.assertEqual(1, configured.count(b'SEGameplayLook::Register(a_registry, g_inputReady'))
        self.assertIn(b'a_deadline.value_or(steady_clock::now() + seconds(5))', configured)
        self.assertIn(b'keyboard input polling did not start within 5000ms', configured)
        self.assertIn(b'"fencedHold"', configured)

    def test_load_lifecycle_is_not_limited_to_keyboard_owned_holds(self):
        configured = self.patch_fixture(look.MAIN_EDITS, 'main.cpp')
        self.assertIn(b'dvb::FreeCamera::EndLoad();\n\t\tdvb::SEGameplayLook::Lifecycle(a_msg->type);', configured)
        native = (Path(__file__).resolve().parents[1] / 'native/devbench' / look.HEADER).read_bytes()
        self.assertIn(b'loading.store(true);\n        worldEpoch.fetch_add(1);', native)
        self.assertIn(b'type == Message::kNewGame || type == Message::kPostLoadGame', native)

    def test_only_engine_relative_event_is_emitted_after_fresh_input_poll_guards(self):
        native = (Path(__file__).resolve().parents[1] / 'native/devbench' / look.HEADER).read_bytes()
        self.assertIn(b'std::atomic<bool>& inputReady', native)
        self.assertIn(b'RE::PlayerCamera::GetSingleton()', native)
        self.assertIn(b'IsLookingControlsEnabled()', native)
        self.assertIn(b'cell->GetFormID() != expectedCell', native)
        self.assertIn(b'worldEpoch.load() != epoch', native)
        self.assertIn(b'queue->mouseEventCount >= RE::BSInputEventQueue::MAX_MOUSE_EVENTS', native)
        self.assertIn(b'if (Clock::now() >= deadline)\n'
                      b'            throw ToolError(409, "relative look pulse expired before enqueue");\n'
                      b'        queue->AddMouseMoveEvent(dx, dy, userEvent());', native)
        self.assertEqual(1, native.count(b'queue->AddMouseMoveEvent'))
        self.assertNotIn(b'SendInput', native)
        self.assertIn(b'"relative look pulse started but completion is unknown; do not resend"', native)
