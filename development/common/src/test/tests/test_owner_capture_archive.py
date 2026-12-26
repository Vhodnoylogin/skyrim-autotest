"""Replay retained owner captures with the original routed executor and modeled providers."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
import json
import shutil
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, inspect_extension, interactive, mapped_images, owner_capture_archive, owner_scene, runner
import test_interactive_owner_scene as scene_fixture


class ProviderPathTests(unittest.TestCase):
    def test_windows_generic_separators_only(self):
        matches = owner_capture_archive._provider_path_matches
        expected = r'D:\Games With Spaces\interactive-captures\owner\original\a.png'
        generic = expected.replace('\\', '/')
        for reported in (expected, generic, expected.replace('\\', '/', 2)):
            self.assertTrue(matches(reported, expected))
        for reported in (None, 123, generic[3:], generic.replace('D:', 'E:'),
                         generic.replace('/owner/', '/owner/../owner/'),
                         generic.replace('/owner/', '/other/'),
                         generic.replace('/original/', '//original/'),
                         generic.replace('a.png', 'b.png'), generic + ':stream'):
            self.assertFalse(matches(reported, expected))
        self.assertFalse(matches(r'/tmp/owner\original/a.png', '/tmp/owner/original/a.png'))


class OwnerCaptureArchiveTests(unittest.TestCase):
    def setUp(self):
        fixture = scene_fixture.InteractiveOwnerSceneTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.prepare_archive(fixture)

    def prepare_archive(self, fixture):
        fixture.attempt_movement = False

        def focus(game, *, activate):
            self.assertEqual(game, fixture.game)
            self.assertIs(activate, False)
            return {'focused': True, 'requested': False, 'reason': 'observe-only', 'attempts': 0,
                    'targetWindow': 31, 'foreground': {'hwnd': 31, 'pid': game['pid'], 'thread': 7},
                    'ownedWindows': [{'hwnd': 31, 'title': 'Skyrim SE', 'class': 'Skyrim'}],
                    'attachment': {'attempted': False, 'attached': False}}

        def module(_backend, game, pin):
            self.assertEqual(game, fixture.game)
            name = pin['basename'].casefold()
            path = str(fixture.fixture.root / name)
            image = {'path': path, 'sha256': pin['sha256'], 'basis': mapped_images.BASIS,
                     'backing': {'ntPath': r'\Device\HarddiskVolume1\fixture' + '\\' + name,
                                 'physicalPath': path, 'size': '321', 'volumeSerial': '4',
                                 'fileId': '0000000000000002', 'createdTime': '1', 'lastWriteTime': '2'},
                     'mapping': {'base': '4096', 'size': '4096'}}
            mapped_images.require_image(name, pin['sha256'], image)
            return image

        with (patch.object(interactive.native, 'alive', side_effect=fixture.fixture.alive),
              patch.object(interactive.native, 'focus_owned', side_effect=focus),
              patch.object(inspect_extension, '_module', side_effect=module),
              patch.object(runner.transport, 'request', side_effect=fixture.endpoint)):
            self.assertEqual(interactive.run(fixture.session, fixture.settings)['reason'], 'owner-finished')
        self.action_id = fixture.links['screenshot']['actionId']
        self.handoff_id = fixture.links['handoff']['actionId']
        self.directory = fixture.fixture.directory
        self.checkpoint = 'owner-' + self.action_id
        self.evidence = self.directory / 'evidence'
        self.evidence.mkdir()
        self.file = self.evidence / (self.checkpoint + '.png')
        self.image = fixture.image
        self.original = fixture.created_image
        manifest = []

        def collect(source, name, kind, *, required):
            self.assertTrue(required)
            output = self.evidence / name
            shutil.copyfile(source, output)
            data = output.read_bytes()
            entry = {'name': name, 'source': str(source), 'kind': kind, 'bytes': len(data),
                     'sha256': hashlib.sha256(data).hexdigest(), 'mtime': source.stat().st_mtime}
            manifest.append(entry)
            return entry

        owner_scene.collect(fixture.session, collect)
        runner.atomic_json(self.evidence / 'manifest.json', manifest)
        fixture.state.update(done=True, restored=True, collectionErrors=[], collectionComplete=True,
                             result='passed', gameEdition=fixture.state['configuration']['game_edition'],
                             windowsFault=None)
        fixture.session.save()
        fixture.session.log('evidence-collected', segment=None, artifacts=manifest, complete=True, errors=[])
        runner.Session.report(fixture.session)

    def replay(self):
        return owner_capture_archive.verify(self.directory, self.action_id)

    def assert_refused(self):
        found = self.replay()
        self.assertEqual(found['status'], 'unverified', found)
        self.assertTrue(found.get('reason'), found)

    def change_row(self, predicate, edit, *, every=False):
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        matches = [position for position, row in enumerate(rows) if predicate(row)]
        self.assertTrue(matches)
        if not every:
            self.assertEqual(len(matches), 1)
        for index in reversed(matches):
            if edit is None:
                del rows[index]
            else:
                edit(rows[index])
        journal.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')

    def test_verifies_archive_and_reports_cli_result_without_contacting_the_game(self):
        unavailable = AssertionError('archive verifier consulted live game state')
        with (patch.object(runner.transport, 'request', side_effect=unavailable),
              patch.object(interactive.native, 'alive', side_effect=unavailable),
              patch.object(mapped_images, 'collect', side_effect=unavailable)):
            verified = self.replay()
            self.assertEqual(verified['status'], 'verified', verified)
            self.assertEqual(verified['handoffActionId'], self.handoff_id)
            self.assertEqual(verified['imageSha256'], hashlib.sha256(self.image).hexdigest())
            self.assertIs(verified['visualContentVerified'], False)
            with redirect_stdout(StringIO()) as output:
                code = cli.main(['verify-owner-capture', '--run-directory', str(self.directory),
                                 '--action-id', self.action_id])
            self.assertEqual(code, 0, output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['status'], 'verified')

    def test_verifies_relocated_collected_evidence_without_original_game_paths(self):
        relocated = self.directory.with_name('relocated-archive')
        relocated.mkdir()
        for name in ('state.json', 'result.json', 'steps.jsonl'):
            shutil.copyfile(self.directory / name, relocated / name)
        shutil.copytree(self.evidence, relocated / 'evidence')
        self.original.unlink()
        (self.directory / 'interactive-captures' / (self.checkpoint + '.receipt.json')).unlink()
        self.assertFalse((relocated / 'interactive-captures').exists())
        verified = owner_capture_archive.verify(relocated, self.action_id)
        self.assertEqual(verified['status'], 'verified', verified)
        self.assertEqual(verified['image'], 'evidence/' + self.file.name)

    def test_terminal_game_failure_does_not_relabel_an_observed_collected_capture(self):
        for name in ('state.json', 'result.json'):
            record_path = self.directory / name
            record = json.loads(record_path.read_bytes())
            record.update(result='failed', restored=False, gameTermination={'exitCodeHex': '0xC0000005'})
            runner.atomic_json(record_path, record)
        result = self.replay()
        self.assertEqual(result['status'], 'verified', result)

    def test_refuses_missing_original_strict_descriptor_with_unchanged_saved_receipt(self):
        self.change_row(lambda row: row['kind'] == 'interactive-owner-capture-admitted'
                        and row.get('interactiveActionId') == self.action_id, None)
        self.assert_refused()

    def test_refuses_changed_native_provider_completion_in_original_event_window(self):
        def includes_original_ready(row):
            return (row['kind'] == 'owned-save-lifecycle-envelope' and row.get('interactiveActionId') == self.action_id
                    and any(event['topic'] == 'capture.ready' for event in row['envelope']['events']))

        def degrade(row):
            ready, = [event for event in row['envelope']['events'] if event['topic'] == 'capture.ready']
            ready['data']['uiExcluded'] = False

        self.change_row(includes_original_ready, degrade)
        self.assert_refused()

    def test_refuses_missing_native_capture_reply_even_with_verified_artifact(self):
        self.change_row(lambda row: row.get('tool') == 'capture' and row.get('interactiveActionId') == self.action_id
                        and row['args'].get('checkpointId') == self.checkpoint, None)
        self.assert_refused()

    def test_refuses_same_cell_from_different_owned_world_generation(self):
        def cross_world(row):
            row['generation'] += 1

        self.change_row(lambda row: row['kind'] == 'platform-current-world-validated'
                        and row.get('interactiveActionId') == self.action_id and row['cursor'] == 4,
                        cross_world, every=True)
        self.assert_refused()

    def test_refuses_changed_collected_png_even_with_unchanged_original_png(self):
        self.file.write_bytes(self.image[:-1] + bytes([self.image[-1] ^ 1]))
        self.assert_refused()

    def test_refuses_missing_collected_png_even_with_unchanged_original_png(self):
        self.file.unlink()
        with redirect_stdout(StringIO()) as output:
            code = cli.main(['verify-owner-capture', '--run-directory', str(self.directory),
                             '--action-id', self.action_id])
        self.assertEqual(code, 2, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['status'], 'unverified')

    def test_refuses_duplicate_collected_manifest_entry(self):
        manifest_path = self.evidence / 'manifest.json'
        rows = json.loads(manifest_path.read_bytes())
        rows.append(dict(next(row for row in rows if row['kind'] == 'owner-capture-original')))
        runner.atomic_json(manifest_path, rows)
        self.assert_refused()

    def test_refuses_unobserved_terminal_route_despite_original_completion_and_png(self):
        def unobserved(row):
            action, = [entry for entry in row['actions'] if entry['actionId'] == self.action_id]
            self.assertEqual(action['state'], 'completed')
            action['observed'] = False

        self.change_row(lambda row: row['kind'] == 'interactive-route-closed', unobserved)
        self.assert_refused()

    def test_refuses_local_verified_png_without_original_linked_observation(self):
        self.change_row(lambda row: row['kind'] == 'interactive-observation-completed'
                        and row.get('actionId') == self.action_id, None)
        self.assert_refused()

    def test_refuses_crossed_source_command_even_with_original_png_and_route_close(self):
        self.change_row(lambda row: row['kind'] == 'interactive-source-bound'
                        and row.get('actionId') == self.action_id,
                        lambda row: row['source'].update(commandId='e' * 32))
        self.assert_refused()


class InstalledHardwareOwnerCaptureArchiveTests(unittest.TestCase):
    def test_original_archive_requires_current_steamvr_brackets(self):
        hardware = scene_fixture.InstalledVROwnerSceneTests()
        hardware.setUp()
        self.addCleanup(hardware.doCleanups)
        archive = OwnerCaptureArchiveTests()
        archive.prepare_archive(hardware.scenes)

        verified = archive.replay()
        self.assertEqual(verified['status'], 'verified', verified)
        for filename in ('state.json', 'result.json'):
            path = archive.directory / filename
            payload = json.loads(path.read_bytes())
            capture = payload['ownerSceneCaptures'][archive.action_id]
            capture['hardwareSceneAfter']['scene']['scenePid'] += 1
            runner.atomic_json(path, payload)

        failed = archive.replay()
        self.assertEqual(failed['status'], 'unverified')
        self.assertIn('installed SteamVR route', failed['reason'])


if __name__ == '__main__':
    unittest.main()
