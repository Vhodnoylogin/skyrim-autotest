import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, native, vr_pin_review, vr_startup


class SteamVRPinReviewTests(unittest.TestCase):
    BUILD = '27305959'
    CLOSED = [{'pid': 4, 'parent': 0, 'name': 'System'}]

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary).resolve()
        self.steamapps = self.root / 'steamapps'
        self.runtime = self.steamapps / 'common/SteamVR'
        self.manifest = self.steamapps / 'appmanifest_250820.acf'
        self.registration = self.root / 'openvrpaths.vrpath'
        self.config = self.root / 'previous.json'
        logs = self.root / 'logs'
        logs.mkdir()
        self.paths = {'runtime': [str(self.runtime)], 'config': [str(self.root)], 'log': [str(logs)]}
        self.registration.write_text(json.dumps(self.paths), encoding='utf-8')
        self.images = {}
        for name, (relative, _) in vr_startup.custody.IMAGES.items():
            image = self.runtime / relative
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(name.encode())
            self.images[name] = image
        self.appstate = ('"AppState" { "appid" "250820" "StateFlags" "4" "installdir" "SteamVR" '
                         f'"buildid" "{self.BUILD}" "TargetBuildID" "{self.BUILD}" '
                         '"LauncherPath" "D:\\\\A\\\"B\\\\Steam.exe" '
                         '"InstalledDepots" { "250821" { "manifest" "99" } "appid" "17" } }')
        self.manifest.write_text(self.appstate, encoding='utf-8')
        self.previous = vr_startup.prepare_process_custody(self.registration, exact=True)
        self.config.write_text(json.dumps({'vr_process_custody': self.previous}), encoding='utf-8')
        self.changed = self.images['vrstartup.exe']
        self.changed.write_bytes(b'new image')
        self.inventory = self.enterContext(patch.object(native, 'processes', return_value=self.CLOSED))
        self.trust = self.enterContext(patch.object(vr_pin_review, '_signature', return_value={
            'status': 'Valid', 'subject': vr_pin_review._VALVE_SUBJECT,
        }))

    def review(self):
        return vr_pin_review.review(self.config, self.registration, self.BUILD)

    def test_review_reports_old_and_new_hashes_and_normal_preflight_rechecks_them(self):
        prior_bytes = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'SteamVR runtime image changed'):
            vr_startup.preflight(self.previous, self.runtime, self.paths)
        candidate = self.review()
        self.trust.assert_called_once()
        trusted_copy = self.trust.call_args.args[0]
        self.assertEqual(trusted_copy.name, self.changed.name)
        self.assertNotEqual(trusted_copy, self.changed)
        report = candidate['steamvrReview']
        self.assertEqual(report['appId'], '250820')
        self.assertEqual(report['buildId'], self.BUILD)
        self.assertEqual(report['manifestSha256'], vr_startup.custody.digest(self.manifest))
        self.assertEqual(report['previousConfigSha256'], vr_startup.custody.digest(self.config))
        changed = report['changedImages']
        self.assertEqual(set(changed), {'bin/win64/vrstartup.exe'})
        self.assertEqual(changed['bin/win64/vrstartup.exe']['oldSha256'], self.previous['images']['vrstartup.exe'])
        self.assertEqual(changed['bin/win64/vrstartup.exe']['newSha256'], vr_startup.custody.digest(self.changed))
        reviewed = candidate['vr_process_custody']
        vr_startup.preflight(reviewed, self.runtime, self.paths)
        self.assertEqual(self.config.read_bytes(), prior_bytes)
        self.assertEqual(self.inventory.call_count, 2)
        self.changed.write_bytes(b'second update')
        with self.assertRaisesRegex(ValueError, 'SteamVR runtime image changed'):
            vr_startup.preflight(reviewed, self.runtime, self.paths)

    def test_invalid_appstate_refuses_before_signature(self):
        for content in (
            self.appstate.replace('250820', '250821'),
            self.appstate.replace(self.BUILD, '27305960'),
            self.appstate.replace('"StateFlags" "4"', '"StateFlags" "6"'),
            self.appstate.replace('"installdir" "SteamVR"', '"installdir" ".."'),
            self.appstate.replace('"appid" "250820"', '"appid" "250820" "APPID" "17"'),
            self.appstate.replace('"appid" "250820"', ''),
            self.appstate.replace('"appid" "250820"', '"appid" { "id" "250820" }'),
            self.appstate.replace('"appid" "250820"', '"appid" ??? "250820"'),
            self.appstate + ' { }',
            self.appstate[:-1],
        ):
            with self.subTest(content=content):
                self.manifest.write_text(content, encoding='utf-8')
                with self.assertRaises(ValueError):
                    self.review()
        self.trust.assert_not_called()

    def test_previous_policy_for_a_different_installation_refuses(self):
        self.previous['runtime'] = str(self.root / 'SteamVR elsewhere')
        self.config.write_text(json.dumps({'vr_process_custody': self.previous}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'same Steam library'):
            self.review()
        self.trust.assert_not_called()

    def test_untrusted_or_non_valve_images_refuse(self):
        for status, subject in (
            ('NotSigned', None),
            ('UnknownError', vr_pin_review._VALVE_SUBJECT),
            ('Valid', 'CN=Valve Corp. Example, O=Valve Corp.'),
        ):
            with self.subTest(status=status, subject=subject):
                self.trust.return_value = {'status': status, 'subject': subject}
                with self.assertRaisesRegex(ValueError, 'valid Valve signature'):
                    self.review()

    def test_image_or_app_update_after_signature_refuses(self):
        def mutate_image(path):
            self.assertEqual(path.read_bytes(), b'new image')
            self.changed.write_bytes(b'changed during review')
            return self.trust.return_value

        self.trust.side_effect = mutate_image
        with self.assertRaisesRegex(ValueError, 'inputs changed during verification'):
            self.review()

        def mutate_build(path):
            self.manifest.write_text(self.appstate.replace(self.BUILD, '27305960'), encoding='utf-8')
            return self.trust.return_value

        self.trust.side_effect = mutate_build
        with self.assertRaisesRegex(ValueError, 'build differs from reviewed build'):
            self.review()

    def test_signature_response_cannot_be_reused_for_a_changed_copy(self):
        def mutate_review_copy(path):
            path.write_bytes(b'different signed bytes')
            return self.trust.return_value

        self.trust.side_effect = mutate_review_copy
        with self.assertRaisesRegex(ValueError, 'review copy changed'):
            self.review()

    def test_unknown_or_live_runtime_refuses_on_either_side(self):
        running = [*self.CLOSED, {'pid': 14, 'parent': 4, 'name': 'VRServer.exe'}]
        for rows in ([[]], [running], [self.CLOSED, running]):
            with self.subTest(rows=rows):
                self.inventory.side_effect = rows
                with self.assertRaisesRegex(ValueError, 'inventory unavailable|cold runtime'):
                    self.review()

    @unittest.skipUnless(os.name == 'nt', 'Public SteamVR signature review requires Windows')
    def test_cli_review_and_refusal_do_not_include_a_partial_policy(self):
        argv = ['prepare-vr', '--openvr-paths', str(self.registration), '--review-from', str(self.config)]
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([*argv, '--expected-build', self.BUILD]), 0)
        self.assertEqual(json.loads(output.getvalue())['steamvrReview']['buildId'], self.BUILD)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([*argv, '--expected-build', '27305960']), 2)
        self.assertEqual(set(json.loads(output.getvalue())), {'result', 'reason'})
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(argv), 2)
        self.assertIn('must be supplied together', json.loads(output.getvalue())['reason'])


if __name__ == '__main__':
    unittest.main()
