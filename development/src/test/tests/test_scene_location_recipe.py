"""The optional location decoder must leave unrelated names unchanged."""
import unittest

from tools import apply_devbench_136_arraydecode as decoder
from tools import apply_devbench_136_se_combined as se


class SceneLocationTests(unittest.TestCase):
    source = (
        b'json IdentifyForm(const RE::TESForm* a_form)\n'
        b'if (const char* n = a_form->GetName(); n && *n)\n\t\t\t\tj["name"] = FromGame(n);\n'
        b'if (const char* n = pc->GetName(); n && *n)\n\t\t\t\tj["name"] = FromGame(n);\n'
        b'j["cell"] = IdentifyForm(cell);\n'
        b'j["location"] = IdentifyForm(loc);\n'
    )

    def test_only_location_requests_utf8(self):
        for eol in (b'\n', b'\r\n'):
            result = decoder.scene_location_utf8(self.source.replace(b'\n', eol))
            self.assertEqual(result.count(eol), self.source.count(b'\n') + 1)
            self.assertIn(b'bool locationUtf8 = false', result)
            self.assertIn(b'locationUtf8 && ::MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS', result)
            self.assertIn(b'? std::string(n) : FromGame(n);', result)
            self.assertIn(b'j["location"] = IdentifyForm(loc, true);', result)
            self.assertIn(b'j["cell"] = IdentifyForm(cell);', result)
            self.assertIn(b'pc->GetName(); n && *n)' + eol + b'\t\t\t\tj["name"] = FromGame(n);', result)

    def test_rejects_incomplete_duplicate_or_already_modified_sites(self):
        for data in (self.source.replace(b'loc);', b'other);'), self.source * 2,
                     decoder.scene_location_utf8(self.source)):
            with self.assertRaises(ValueError):
                decoder.scene_location_utf8(data)

    def test_explicit_release_and_composition(self):
        with self.assertRaisesRegex(ValueError, 'vr-modal-text'):
            decoder.prepare(None, '1.39.0', location_utf8=True)
        with self.assertRaisesRegex(ValueError, '1.39.0'):
            decoder.prepare(None, vr_modal_text=True, location_utf8=True)
        with self.assertRaisesRegex(ValueError, '1.39.0'):
            se.prepare(None, location_utf8=True)
