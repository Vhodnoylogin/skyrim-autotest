"""Configuration-only regressions for staged file declarations."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, config, runner, setup


class StagedConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.addCleanup(setattr, config.P, 'value', config.P.value)
        self.addCleanup(setattr, runner, 'ROOT', runner.ROOT)
        self.addCleanup(setattr, runner, 'RUNS', runner.RUNS)
        self.valid_row = {'source': 'staged/example.esp', 'destination': 'Example.esp', 'sha256': 'a' * 64}

    def check_config(self, entries, *, edition='vr', **overrides):
        value = config.template(edition)
        value.update({field: str(self.root / field) for field in config.REQUIRED if field in value})
        value['staged_plugins'] = entries
        value.update(overrides)
        path = self.root / 'operator.json'
        path.write_text(json.dumps(value), encoding='utf-8')
        with redirect_stdout(io.StringIO()) as output:
            exit_code = cli.main(['--config', str(path), 'config-check'])
        return exit_code, json.loads(output.getvalue())

    def assert_refusal(self, invalid_row, *fragments, field='staged_plugins[1]', code='invalid-fields', **overrides):
        exit_code, result = self.check_config([self.valid_row, invalid_row], **overrides)
        self.assertEqual(exit_code, 2, result)
        self.assertEqual(result['result'], 'blocked')
        reason = result['reason'].casefold()
        for fragment in (field, *fragments):
            self.assertIn(fragment, reason)
        self.assertNotIn('private-diagnostic-value', json.dumps(result).casefold())
        detail = result['configurationError']
        self.assertEqual(detail['field'], field)
        self.assertEqual(detail['code'], code)
        return detail

    def test_passive_recovery_limit_is_checked_before_overwrite_or_queue(self):
        from skyrim_autotest import root_builder as rb, root_builder_passive as passive
        policy = dict(mode=passive.MODE, settingsProof=passive.PROOF, mutableGameFiles=[],
                      pluginTreeSha256=rb.SUPPORTED_PLUGIN_SHA256,
                      dataTreeSha256='a' * 64, loaderSha256='b' * 64, mo2ExeSha256='c' * 64)
        model = self.root / 'model.bin'
        model.write_bytes(b'12345')
        row = dict(self.valid_row, source=str(model), destination='SKSE/Plugins/model.bin')
        value = dict(root_builder_passive=policy, staged_plugins=[row])
        with patch.object(rb, 'MAX_FILE_BYTES', 4), patch('skyrim_autotest.dashboard.await_turn') as reserve:
            code, report = self.check_config([row], edition='se', root_builder_passive=policy)
            self.assertEqual(code, 2, report)
            self.assertEqual(report['configurationError']['code'], 'file-too-large')
            self.assertEqual(report['configurationError']['limitBytes'], 4)
            with patch.object(config.P, 'value', value), self.assertRaises(config.ConfigurationError):
                runner.dispatch('test', {}, requester='test')
            reserve.assert_not_called()
            self.assertFalse((self.root / 'overwrite').exists())
            config.check_staging_limits({'staged_plugins': [row]})
            model.write_bytes(b'1234')
            config.check_staging_limits(value)

    def test_extra_claw_metadata_identifies_the_row_and_key(self):
        detail = self.assert_refusal({**self.valid_row, 'bytes': 'private-diagnostic-value'}, 'unexpected', 'bytes')
        self.assertEqual(detail['unexpectedFields'], ['bytes'])

    def test_missing_and_unexpected_keys_are_reported_together(self):
        row = {'destination': 'Example.esp', 'size': 'private-diagnostic-value'}
        detail = self.assert_refusal(row, 'missing', 'sha256', 'source', 'unexpected', 'size')
        self.assertEqual(detail['missingFields'], ['sha256', 'source'])
        self.assertEqual(detail['unexpectedFields'], ['size'])

    def test_nonstandard_field_name_is_redacted(self):
        detail = self.assert_refusal({**self.valid_row, 'private-diagnostic-value\n': 19}, 'unexpected')
        self.assertEqual(detail['unexpectedFields'], ['<nonstandard field name>'])

    def test_non_object_row_identifies_the_index(self):
        self.assert_refusal(['private-diagnostic-value'], 'object', code='invalid-type')

    def test_non_array_staging_declaration_identifies_the_field(self):
        exit_code, report = self.check_config({'private': 'private-diagnostic-value'})
        self.assertEqual(exit_code, 2, report)
        self.assertEqual(report['result'], 'blocked')
        self.assertIn('staged_plugins', report['reason'])
        self.assertEqual(report['configurationError']['field'], 'staged_plugins')
        self.assertEqual(report['configurationError']['code'], 'invalid-type')
        self.assertNotIn('private-diagnostic-value', json.dumps(report).casefold())

    def test_invalid_field_types_return_structured_refusals(self):
        for field, invalid in (
            ('source', ['private-diagnostic-value']),
            ('destination', {'payload': 'private-diagnostic-value'}),
            ('sha256', {'payload': 'private-diagnostic-value'}),
        ):
            with self.subTest(field=field):
                self.assert_refusal({**self.valid_row, field: invalid}, field=f'staged_plugins[1].{field}',
                                    code='invalid-type')

    def test_invalid_field_values_return_structured_refusals(self):
        for field, invalid in (
            ('source', ''),
            ('source', 'private-diagnostic-value\0'),
            ('destination', '../private-diagnostic-value.esp'),
            ('sha256', 'private-diagnostic-value'),
        ):
            with self.subTest(field=field):
                self.assert_refusal({**self.valid_row, field: invalid}, field=f'staged_plugins[1].{field}',
                                    code='invalid-value')

    def test_staging_schema_is_checked_before_a_stale_custody_pin(self):
        custody = {'placeholder': True}
        with patch('skyrim_autotest.vr_process_custody.configuration', side_effect=ValueError('stale custody pin')) as check:
            self.assert_refusal({**self.valid_row, 'bytes': 42}, 'unexpected', 'bytes', vr_process_custody=custody)
            check.assert_not_called()
            exit_code, report = self.check_config([self.valid_row], vr_process_custody=custody)
            self.assertEqual(exit_code, 2, report)
            self.assertEqual(report['reason'], 'stale custody pin')
            check.assert_called_once_with(custody)

    def test_setup_and_doctor_report_staging_shape_before_path_or_dependency_checks(self):
        staged = {**self.valid_row, 'destination': 'SKSE/Plugins/Example.dll'}
        spec = {
            'schemaVersion': 1,
            'game_edition': 'vr',
            'config_directory': 'private-diagnostic-value',
            'paths': {field: 'private-diagnostic-value' for field in config.REQUIRED | {'mo2_exe', 'mo2_ini'}},
            'bridge_port': 8930,
            'required_mods': [],
            'dependencies': [{}],
            'provider': {},
            'destination_allowlist': ['SKSE/Plugins/devbench/config.json', staged['destination']],
            'staged_plugins': [staged, {**staged, 'bytes': 'private-diagnostic-value'}],
        }
        path = self.root / 'setup.json'
        path.write_text(json.dumps(spec), encoding='utf-8')
        for command in ('doctor', 'setup'):
            with (self.subTest(command=command), patch.object(setup, '_absolute', wraps=setup._absolute) as path_check,
                  patch.object(setup, '_pin', wraps=setup._pin) as dependency_check,
                  redirect_stdout(io.StringIO()) as output):
                exit_code = cli.main([command, '--spec', str(path)])
                report = json.loads(output.getvalue())
                self.assertEqual(exit_code, 2, report)
                self.assertEqual(report['result'], 'blocked')
                self.assertIs(report['preparationReady'], False)
                self.assertIs(report['liveQualified'], False)
                self.assertIn('staged_plugins[1]', report['reason'])
                detail = report['configurationError']
                self.assertEqual(detail['field'], 'staged_plugins[1]')
                self.assertEqual(detail['code'], 'invalid-fields')
                self.assertEqual(detail['unexpectedFields'], ['bytes'])
                self.assertNotIn('private-diagnostic-value', json.dumps(report).casefold())
                path_check.assert_called_once_with(str(path), 'specification')
                dependency_check.assert_not_called()

    def test_valid_staging_declarations_remain_valid_for_both_editions(self):
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                exit_code, report = self.check_config([self.valid_row], edition=edition)
                self.assertEqual(exit_code, 0, report)
                self.assertTrue(report['configurationValid'])
                expected = {**self.valid_row, 'source': str((self.root / 'staged' / 'example.esp').resolve())}
                self.assertEqual(config.P.value['staged_plugins'], [expected])
