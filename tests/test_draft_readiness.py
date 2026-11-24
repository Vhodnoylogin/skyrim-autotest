"""File-only draft review preserves recorded Polygon admission."""

from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, draft_readiness, runner


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pin(path):
    return {'path': str(path), 'sha256': digest(path)}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2), encoding='utf-8')


class DraftReadinessTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.mo2 = self.root / 'mo2'
        self.profiles = self.mo2 / 'profiles'
        self.source = self.profiles / 'Source'
        self.source.mkdir(parents=True)
        (self.profiles / 'Other').mkdir()
        self.ini = self.mo2 / 'ModOrganizer.ini'
        self.write_selection('Source')
        self.modlist = self.source / 'modlist.txt'
        self.modlist.write_bytes(b'+Fixture\r\n')
        self.plugins = self.source / 'plugins.txt'
        self.plugins.write_bytes(b'')
        self.loadorder = self.source / 'loadorder.txt'
        self.loadorder.write_bytes(b'Skyrim.esm\r\n')
        self.config = self.root / 'operator.json'
        self.scenario = self.root / 'scenario.json'
        write_json(self.scenario, {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
            {'name': 'observe', 'tool': 'inspect', 'args': {'kind': 'scene'}, 'assert': [{'exists': True}]}]})
        self.draft = self.root / 'order.draft.json'
        self.installation = self.root / 'installation.json'
        self.configuration = {'schemaVersion': 1, 'game_edition': 'se', 'mo2': str(self.mo2),
                              'profiles': str(self.profiles)}
        self.frozen_inputs = [self.ini, self.modlist, self.plugins, self.loadorder]
        self.create_draft()

    def write_selection(self, profile):
        self.ini.write_bytes(f'[General]\r\nselected_profile=@ByteArray({profile})\r\n'.encode('ascii'))

    def create_draft(self):
        write_json(self.config, self.configuration)
        order = {'schemaVersion': 1, 'id': 'offline-source-draft', 'mode': 'automatic',
                 'gameEdition': self.configuration['game_edition'], 'profile': self.source.name,
                 'config': str(self.config), 'scenario': str(self.scenario),
                 'inputs': [pin(path) for path in self.frozen_inputs]}
        write_json(self.draft, order)
        return order

    def create_installation(self, draft_status, *, draft_key='draft'):
        entry = {'profile': self.source.name, 'draftAdmission': draft_status, draft_key: pin(self.draft),
                 'configuration': pin(self.config), 'scenario': pin(self.scenario)}
        write_json(self.installation, {'schemaVersion': 1, 'revision': 'a' * 40,
                                       'profileChecks': {'qualification': entry}})
        return digest(self.installation)

    def file_record(self, report, path, role):
        matches = [entry for entry in report['current']['files']
                   if Path(entry['path']) == path and entry['role'] == role]
        self.assertEqual(len(matches), 1, report['current']['files'])
        return matches[0]

    def snapshot(self):
        return {str(path.relative_to(self.root)): path.read_bytes() if path.is_file() else None
                for path in self.root.rglob('*')}

    def invoke(self, *extra):
        before = self.snapshot()
        with ExitStack() as stack:
            for module, functions in (
                (runner, ('request', 'preflight', 'recover', 'run')),
                (runner.native, ('processes', 'SessionMutex')),
            ):
                for name in functions:
                    stack.enter_context(patch.object(module, name, side_effect=AssertionError(name)))
            output = io.StringIO()
            stack.enter_context(redirect_stdout(output))
            status = cli.main(['review-draft', '--draft', str(self.draft), *extra])
        self.assertEqual(self.snapshot(), before)
        return status, json.loads(output.getvalue())

    def assert_offline(self, report, status):
        self.assertEqual(report['status'], status)
        self.assertIs(report['authorizesRun'], False)

    def test_matching_inputs_and_empty_order_file_keep_recorded_hold(self):
        receipt_hash = self.create_installation('blocked-pinned-input-drift', draft_key='previousDraft')
        status, report = self.invoke('--installation', str(self.installation), '--installation-sha256', receipt_hash)
        self.assertEqual(status, 0)
        self.assert_offline(report, 'checks-passed')
        self.assertEqual(report['recordedAdmission'], {
            'status': 'blocked-pinned-input-drift',
            'installation': pin(self.installation),
            'draft': pin(self.draft),
            'profileCheck': 'qualification',
            'binding': 'previousDraft',
        })
        self.assertEqual(report['current']['profile']['status'], 'matches')
        self.assertEqual(report['current']['rootBuilder']['status'], 'not-configured')
        expected = [(self.config, 'config'), (self.scenario, 'scenario'), (self.ini, 'mo2-ini')]
        expected.extend((path, 'input') for path in self.frozen_inputs if path != self.ini)
        for path, role in expected:
            sample = self.file_record(report, path, role)
            self.assertEqual(sample['status'], 'matched')
            self.assertEqual(sample['expectedSha256'], digest(path))
            self.assertEqual(sample['observedSha256'], digest(path))

    def test_changed_and_missing_inputs_have_independent_current_findings(self):
        original = pin(self.modlist)
        missing = pin(self.loadorder)
        receipt_hash = self.create_installation('requires-live-selection-check')
        self.modlist.write_bytes(b'-Fixture\r\n')
        self.loadorder.unlink()
        status, report = self.invoke('--installation', str(self.installation), '--installation-sha256', receipt_hash)
        self.assertEqual(status, 2)
        self.assert_offline(report, 'blocked')
        self.assertEqual(report['recordedAdmission']['status'], 'requires-live-selection-check')
        sample = self.file_record(report, self.modlist, 'input')
        self.assertEqual(sample['status'], 'changed')
        self.assertEqual(sample['expectedSha256'], original['sha256'])
        self.assertEqual(sample['observedSha256'], digest(self.modlist))
        sample = self.file_record(report, self.loadorder, 'input')
        self.assertEqual(sample['status'], 'missing')
        self.assertEqual(sample['expectedSha256'], missing['sha256'])
        self.assertIsNone(sample.get('observedSha256'))
        self.assertEqual(self.file_record(report, self.ini, 'mo2-ini')['status'], 'matched')

    def test_profile_can_mismatch_when_frozen_files_match(self):
        self.write_selection('Other')
        self.create_draft()
        status, report = self.invoke()
        self.assertEqual(status, 2)
        self.assert_offline(report, 'blocked')
        self.assertEqual(report['current']['profile']['status'], 'mismatch')
        self.assertEqual(report['current']['profile']['requested'], 'Source')
        self.assertEqual(report['current']['profile']['persisted'], 'Other')
        self.assertEqual(self.file_record(report, self.ini, 'mo2-ini')['status'], 'matched')

    def test_unpinned_ini_is_observed_without_attributing_a_frozen_match(self):
        self.frozen_inputs.remove(self.ini)
        self.create_draft()
        status, report = self.invoke()
        self.assertEqual(status, 0)
        self.assert_offline(report, 'checks-passed')
        self.assertEqual(report['current']['profile']['status'], 'matches')
        sample = self.file_record(report, self.ini, 'mo2-ini')
        self.assertEqual(sample['status'], 'observed')
        self.assertIsNone(sample.get('expectedSha256'))
        self.assertEqual(sample['observedSha256'], digest(self.ini))

    def test_root_builder_marker_and_backup_presence_are_independent_of_pins(self):
        data = self.mo2 / 'RootBuilderData'
        backup = data / 'Backup'
        backup.mkdir(parents=True)
        self.configuration.update(game_edition='vr', root_builder_data=str(data))
        self.create_draft()
        status, report = self.invoke()
        self.assertEqual(status, 0)
        self.assert_offline(report, 'checks-passed')
        self.assertEqual(report['current']['rootBuilder']['status'], 'clear')
        marker = data / 'BuildData.json'
        marker.write_bytes(b'{}')
        status, report = self.invoke()
        self.assertEqual(status, 2)
        self.assert_offline(report, 'blocked')
        self.assertEqual(report['current']['rootBuilder']['status'], 'active-build-marker')
        marker.unlink()
        backup.rmdir()
        status, report = self.invoke()
        self.assertEqual(status, 2)
        self.assert_offline(report, 'blocked')
        self.assertEqual(report['current']['rootBuilder']['status'], 'backup-missing')

    def test_receipt_pin_and_draft_contents_are_required_for_recorded_admission(self):
        receipt_hash = self.create_installation('blocked-pinned-input-drift')
        with self.assertRaises(ValueError):
            draft_readiness.review(self.draft, self.installation, '0' * 64)
        with self.draft.open('ab') as stream:
            stream.write(b'\n')
        status, report = self.invoke('--installation', str(self.installation), '--installation-sha256', receipt_hash)
        self.assertEqual(status, 2)
        self.assertNotEqual(report.get('status'), 'checks-passed')
        self.assertIsNot(report.get('authorizesRun'), True)
        self.assertIsNone(report.get('recordedAdmission'))

    def test_explicit_bridge_token_cannot_be_read_or_reported_as_a_pin(self):
        token = self.root / 'private-probe-token.txt'
        token.write_bytes(b'private-probe-token-value')
        token_digest = digest(token)
        ordinary_open = Path.open

        def guard_token(path, *args, **kwargs):
            if path == token:
                raise AssertionError('Draft review opened a bridge token')
            return ordinary_open(path, *args, **kwargs)

        for role in ('input', 'scenario'):
            with self.subTest(role=role):
                self.configuration['bridge_token'] = token.name
                order = self.create_draft()
                if role == 'input':
                    order['inputs'].append(pin(token))
                else:
                    order['scenario'] = str(token)
                write_json(self.draft, order)
                with patch.object(Path, 'open', autospec=True, side_effect=guard_token):
                    try:
                        report = draft_readiness.review(self.draft)
                    except ValueError as error:
                        output = str(error)
                    else:
                        self.assert_offline(report, 'blocked')
                        output = json.dumps(report)
                self.assertNotIn(token.name, output)
                self.assertNotIn('private-probe-token-value', output)
                self.assertNotIn(token_digest, output)

    def test_input_changed_while_reading_is_reported_without_a_digest(self):
        frozen = digest(self.modlist)
        checked_info = draft_readiness._checked_info
        calls = []

        def replace_input(path, *, directory):
            if path == self.modlist:
                calls.append(path)
                if len(calls) == 2:
                    self.modlist.write_bytes(b'-A different staged input\r\n')
            return checked_info(path, directory=directory)

        with patch.object(draft_readiness, '_checked_info', side_effect=replace_input):
            report = draft_readiness.review(self.draft)
        self.assert_offline(report, 'blocked')
        sample = self.file_record(report, self.modlist, 'input')
        self.assertEqual(sample['status'], 'unstable')
        self.assertEqual(sample['expectedSha256'], frozen)
        self.assertIsNone(sample.get('observedSha256'))

    @unittest.skipUnless(os.name == 'nt', 'Windows file metadata behavior')
    def test_windows_file_with_distinct_creation_and_modification_times(self):
        original = self.modlist.lstat()
        modified = original.st_ctime_ns - 60_000_000_000
        os.utime(self.modlist, ns=(original.st_atime_ns, modified))
        info = self.modlist.lstat()
        self.assertNotEqual(info.st_ctime_ns, info.st_mtime_ns)
        status, report = self.invoke()
        self.assertEqual(status, 0)
        self.assert_offline(report, 'checks-passed')
        sample = self.file_record(report, self.modlist, 'input')
        self.assertEqual(sample['status'], 'matched')
        self.assertEqual(sample['observedSha256'], digest(self.modlist))

    def test_snapshot_compares_windows_path_and_handle_metadata_in_each_view(self):
        initial = self.modlist.lstat()
        checked_info = draft_readiness._checked_info
        shared = {name: getattr(initial, name) for name in ('st_dev', 'st_ino', 'st_size', 'st_mtime_ns')}
        path_view = dict(shared, st_mode=stat.S_IFREG | 0o777, st_ctime_ns=100)
        handle_view = dict(shared, st_mode=stat.S_IFREG | 0o666, st_ctime_ns=200)
        cases = (
            ('stable', {}, {}, {}, None),
            ('changed-path', {'st_ctime_ns': 101}, {}, {}, 'File or directory changed during reading'),
            ('changed-handle', {}, {}, {'st_ctime_ns': 201}, 'File or directory changed during reading'),
            ('different-file', {}, {'st_ino': initial.st_ino + 1}, {}, 'Path was replaced before reading'),
            ('different-kind', {}, {'st_mode': stat.S_IFDIR | 0o666}, {}, 'Path was replaced before reading'),
        )
        for name, path_after, handle_before, handle_after, error in cases:
            with self.subTest(name=name):
                path_samples = iter((SimpleNamespace(**path_view), SimpleNamespace(**(path_view | path_after))))

                def observe_path(path, *, directory):
                    return next(path_samples) if path == self.modlist else checked_info(path, directory=directory)

                handle_samples = [SimpleNamespace(**(handle_view | change)) for change in (handle_before, handle_after)]
                with (patch.object(draft_readiness, '_checked_info', side_effect=observe_path),
                      patch.object(draft_readiness.os, 'fstat', side_effect=handle_samples)):
                    if error is None:
                        observed, _ = draft_readiness._snapshot(self.modlist)
                        self.assertEqual(observed, digest(self.modlist))
                    else:
                        with self.assertRaisesRegex(draft_readiness.FileObservationError, error) as failure:
                            draft_readiness._snapshot(self.modlist)
                        self.assertEqual(failure.exception.status, 'unstable')

    def test_ambiguous_or_relative_draft_is_rejected(self):
        order = self.create_draft()
        relative = {**order, 'config': self.config.name}
        write_json(self.draft, relative)
        with self.assertRaises(ValueError):
            draft_readiness.review(self.draft)
        write_json(self.draft, order)
        raw = self.draft.read_bytes().replace(b'"schemaVersion": 1,', b'"schemaVersion": 1, "schemaVersion": 1,', 1)
        self.draft.write_bytes(raw)
        status, report = self.invoke()
        self.assertEqual(status, 2)
        self.assertNotEqual(report.get('status'), 'checks-passed')
        self.assertIsNot(report.get('authorizesRun'), True)


if __name__ == '__main__':
    unittest.main()
