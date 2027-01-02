"""Check asset pins against the same frozen plan used at dispatch."""

from copy import deepcopy
import time
import unittest
from unittest.mock import Mock

from skyrim_autotest import launch_vfs, plugin_order, provider_plan

from test_bridge_vfs import CONTEXT, ENTRIES, PROFILE_DIR, UNWANTED, absence_pins, missing_row, observation


class LaunchVfsPlanTests(unittest.TestCase):
    def test_native_lease_vfs_is_bound_to_the_profile_and_each_launch(self):
        requested = dict(requiredMods=['Host'], pluginOrder=dict(active=['A.esp'], inactive=[]))
        checks = dict(requested, verified=True, modOrderSha256='c'*64, pluginOrderSha256='d'*64)
        pins = [ENTRIES[0], dict(ENTRIES[1], path='A.esp'), *absence_pins(1)]
        cfg = dict(bridge_environment='mo2-environment/1', vfs_pins=pins, required_mods=['Host'],
                   plugin_order_pins=requested['pluginOrder'])
        lease = dict(CONTEXT, leaseId='a'*32, requirements=checks, manager=dict(pid=24))
        state = dict(id='run', configuration=cfg, environmentLease=lease, bridgeOwnsProfile=True,
                     preflight=dict(sourceDevBench=launch_vfs.normalize_pins(pins)[0]))
        target = dict(runId='run', context=CONTEXT, manager=lease['manager'], observedAt=time.time(),
                      operationId='first', bridgePort=8930)
        files = observation()['files']
        files[1]['path'] = 'A.esp'
        files.append(missing_row(pins[-1]['path']))
        data = dict(checked=3, mismatches=0, items=[dict(row, matches=True, expected=pin)
                    for row,pin in zip(files,pins)])
        row = dict(leaseId=lease['leaseId'], evidence=dict(requirements=checks, vfs=data))
        self.assertTrue(launch_vfs.required(cfg))
        proof = launch_vfs.environment_proof(state, target, row)
        launch_vfs.require_proof(proof, state=state, target=target)
        with self.assertRaises(ValueError):
            launch_vfs.require_proof(proof, state=state, target=dict(target, operationId='second'))
        for pos, field, value in ((0,'matches',1), (0,'sha256','c'*64), (0,'expected',pins[1]),
                                  (1,'real',pins[0]['real']), (2,'status','verified'), (2,'winner','Unknown')):
            bad = deepcopy(proof)
            bad['vfs']['items'][pos][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                launch_vfs.require_proof(bad, state=state, target=target)
        bad = deepcopy(proof)
        bad['requirements']['pluginOrder']['active'] = []
        with self.assertRaises(ValueError):
            launch_vfs.require_proof(bad, state=state, target=target)

    def setUp(self):
        self.configuration = {
            'overwrite': r'D:\MO2\overwrite',
            'staged_plugins': [{'destination': 'SKSE/Plugins/Example.dll', 'sha256': 'a' * 64},
                               {'destination': 'DataExample.esp', 'sha256': 'b' * 64}],
            'vfs_pins': [
                {'path': 'dataexample.esp', 'sha256': 'b' * 64, 'real': 'd:/mo2/overwrite/DataExample.esp'},
                {'path': r'Meshes\Body.nif', 'sha256': 'c' * 64, 'real': r'D:\MO2\Mods\Body\Meshes\Body.nif'},
            ],
        }

    def test_merge_retains_the_staged_write_requirements(self):
        entries = launch_vfs.configured_plan(self.configuration)
        self.assertEqual([entry['path'] for entry in entries],
                         ['SKSE/Plugins/Example.dll', 'DataExample.esp', 'Meshes/Body.nif'])
        written = [{'destination': entries[0]['real'], 'sha256': entries[0]['sha256']}]
        state = {'configuration': self.configuration, 'stagedPlugins': written}
        with self.assertRaisesRegex(ValueError, 'staged file write receipt: DataExample.esp'):
            launch_vfs.plan(state)
        written.append({'destination': entries[1]['real'], 'sha256': entries[1]['sha256']})
        self.assertEqual(launch_vfs.plan(state), entries)

    def test_merge_refuses_mismatched_staged_asset_origin_or_content(self):
        for field, value in {'sha256': 'd' * 64, 'real': r'D:\MO2\Mods\Extra\DataExample.esp'}.items():
            with self.subTest(field=field):
                pin = {**self.configuration['vfs_pins'][0], field: value}
                configuration = {**self.configuration, 'vfs_pins': [pin]}
                with self.assertRaisesRegex(ValueError, 'conflicts with the staged file: DataExample.esp'):
                    launch_vfs.configured_plan(configuration)

    def test_invalid_paths_aliases_and_combined_quota_are_refused(self):
        pin = self.configuration['vfs_pins'][1]
        for pins, reason in (
                ([{**pin, 'path': '../Outside.nif'}], 'Data-relative path'),
                ([pin, {**pin, 'path': 'meshes/body.nif'}], 'Duplicate'),
                ([{**pin, 'path': f'Meshes/{index}.nif'} for index in range(256)], '1..256'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                launch_vfs.configured_plan({**self.configuration, 'vfs_pins': pins})

    def test_absence_only_plan_requires_vfs_without_a_staging_write_receipt(self):
        configuration = {'vfs_pins': [{'path': r'SKSE\Plugins\Off.dll', 'absent': True}]}
        self.assertTrue(launch_vfs.required(configuration))
        self.assertEqual(launch_vfs.plan({'configuration': configuration}), [
            {'path': 'SKSE/Plugins/Off.dll', 'absent': True},
        ])

    def test_required_active_plugin_must_have_a_staged_or_explicit_positive_pin(self):
        order = plugin_order.policy({'active': ['DataExample.esp', 'Installed.esp']})
        configuration = {**self.configuration, 'plugin_order_pins': order, 'vfs_pins': []}
        with self.assertRaisesRegex(ValueError, 'positive VFS pin or staging for: Installed.esp'):
            launch_vfs.configured_plan(configuration)
        configuration['vfs_pins'] = [{'path': 'Installed.esp', 'absent': True}]
        with self.assertRaisesRegex(ValueError, 'positive VFS pin or staging for: Installed.esp'):
            launch_vfs.configured_plan(configuration)
        installed = {'path': 'Installed.esp', 'sha256': 'd' * 64, 'real': r'D:\MO2\Mods\Mod\Installed.esp'}
        configuration['vfs_pins'] = [installed]
        self.assertEqual([row['path'] for row in launch_vfs.configured_plan(configuration)],
                         ['SKSE/Plugins/Example.dll', 'DataExample.esp', 'Installed.esp'])

    def test_absence_conflicts_with_any_staged_destination(self):
        for stage in self.configuration['staged_plugins']:
            destination = stage['destination'].swapcase().replace('/', '\\')
            configuration = {**self.configuration, 'vfs_pins': [{'path': destination, 'absent': True}]}
            with self.subTest(destination=destination), self.assertRaisesRegex(ValueError, 'staged'):
                launch_vfs.configured_plan(configuration)

    def test_absence_and_presence_must_not_alias_in_a_combined_plan(self):
        present = self.configuration['vfs_pins'][1]
        absent = {'path': present['path'].swapcase().replace('\\', '/'), 'absent': True}
        config = {**self.configuration, 'vfs_pins': [present, absent]}
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            launch_vfs.configured_plan(config)

    def test_installed_dll_pin_conflicts_with_a_required_provider(self):
        configuration = {'game_edition': 'se', 'vfs_pins': [
            {'path': 'SKSE/Plugins/Provider.dll', 'real': r'D:\MO2\mods\Example\Provider.dll', 'sha256': 'a' * 64},
        ], 'inspect_dependencies': {'example': {'modules': {'provider.dll': 'b' * 64}}}}
        scenario = {'steps': [{'tool': 'inspect', 'args': {'kind': 'example'}}]}
        with self.assertRaisesRegex(ValueError, 'Conflicting DLL SHA-256 pins for provider.dll: VFS pin'):
            provider_plan.validate(configuration, scenario, {})

    def test_dll_absence_conflicts_only_when_the_selected_steps_need_it(self):
        configuration = {'game_edition': 'se', 'vfs_pins': [
            {'path': 'SKSE/Plugins/Provider.dll', 'absent': True},
        ], 'inspect_dependencies': {'example': {'modules': {'provider.dll': 'b' * 64}}}}
        provider_plan.validate(configuration, {'steps': []}, {})
        scenario = {'steps': [{'tool': 'inspect', 'args': {'kind': 'example'}}]}
        with self.assertRaisesRegex(ValueError, 'provider.dll to be absent.*requires it'):
            provider_plan.validate(configuration, scenario, {})


class LaunchVfsArchiveTests(unittest.TestCase):
    def byte_limit_fixture(self):
        run = '20261214-164042-50e2c2'
        state = {'id': run, 'testProfile': PROFILE_DIR, 'configuration': {'vfs_pins': ENTRIES}}
        target = {'runId': run, 'operationId': 'reservation-byte-limit', 'bridgePort': 8910,
                  'context': CONTEXT, 'observedAt': time.time() - 1}
        reply = observation()
        limited = deepcopy(reply)
        limited['complete'] = False
        limited['files'][1].update(status='byte-limit', sha256=None)
        parts = [{**deepcopy(reply), 'count': 1, 'files': [row]} for row in reply['files']]
        return state, target, limited, parts

    def capture_limits(self, state, target, responses):
        request = Mock(side_effect=responses)
        proof = launch_vfs.capture(state, target, {'vfsBatchVerification': True},
                                   token='test-only', deadline=time.monotonic() + 5, request=request)
        return proof, request

    def test_byte_limited_proof_requires_every_verified_batch_in_two_passes(self):
        state, target, limited, parts = self.byte_limit_fixture()
        proof, request = self.capture_limits(state, target, [limited, *parts, *parts])
        self.assertEqual(proof['schemaVersion'], 3)
        self.assertEqual([call.args[2]['paths'] for call in request.call_args_list],
                         [[entry['path'] for entry in ENTRIES]] + [[entry['path']] for entry in ENTRIES] * 2)
        self.assertTrue(all(call.args[2]['expectedServerBootId'] == CONTEXT['serverBootId']
                            and call.args[2]['expectedInstance'] == CONTEXT['instanceId']
                            and call.args[2]['expectedProfile'] == CONTEXT['profile']
                            for call in request.call_args_list))
        launch_vfs.require_proof(proof, state=state, target=target)
        for changes in ({'batches': proof['batches'][:-1]}, {'batches': proof['batches'][::-1]},
                        {'batches': [proof['batches'][0]] * 2}, {'schemaVersion': 1},
                        {'operationId': 'foreign-reservation'}):
            with self.subTest(changes=changes.keys()), self.assertRaises(ValueError):
                launch_vfs.require_proof({**proof, **changes}, state=state, target=target)

    def test_batched_launch_refuses_drift_and_nonsplittable_failures(self):
        state, target, limited, parts = self.byte_limit_fixture()
        new_generation = deepcopy(parts[1])
        for sample in new_generation['snapshot']['observations'].values():
            sample['bridgeMutation']['generation'] += 1
        new_winner = deepcopy(parts[0])
        new_winner['files'][0].update(winner='Other', origins=['Other'])
        new_hash = deepcopy(parts[0])
        new_hash['files'][0]['sha256'] = 'b' * 64
        singleton = {**parts[1], 'complete': False, 'files': [limited['files'][1]]}
        other_failure = deepcopy(limited)
        other_failure['files'][0].update(status='time-limit', sha256=None)
        for replies, reason in (
                ([limited, parts[0], new_generation], 'generation changed'),
                ([limited, *parts, new_winner], 'winner changed'),
                ([limited, *parts, new_hash], 'SHA-256 differs'),
                ([limited, parts[0], singleton], 'byte limit prevented'),
                ([other_failure], 'did not verify a loose file')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.capture_limits(state, target, replies)

    def test_expanded_observation_requires_bound_capacity_in_success_and_refusal(self):
        entries = absence_pins(152)
        run = '20261124-100432-f1e6d9'
        state = {'id': run, 'testProfile': PROFILE_DIR, 'configuration': {'vfs_pins': entries}}
        target = {'runId': run, 'operationId': 'reservation-expanded', 'bridgePort': 8910, 'context': CONTEXT,
                  'observedAt': time.time() - 1}
        rows = [missing_row(entry['path']) for entry in entries]
        reply = observation()
        reply.update(count=len(entries), files=rows)
        options = {'token': 'test-only', 'deadline': time.monotonic() + 5, 'request': Mock(return_value=reply)}
        capabilities = {'vfsBatchVerification': True, 'vfsBatchPathLimit': 256}
        success = launch_vfs.capture(state, target, capabilities, **options)
        launch_vfs.require_proof(success, state=state, target=target)

        rows[-1].update(status='archive-member', winner='Inherited Overlay', origins=['Inherited Overlay'],
                        archive='Legacy.bsa')
        reply['complete'] = False
        with self.assertRaises(launch_vfs.VfsRefused) as refused:
            launch_vfs.capture(state, target, capabilities, **options)
        rejection = refused.exception.proof
        self.assertEqual(launch_vfs.require_refusal(rejection, state=state, target=target), [rows[-1]])

        for proof, check in ((success, launch_vfs.require_proof), (rejection, launch_vfs.require_refusal)):
            self.assertEqual((proof['schemaVersion'], proof['vfsBatchPathLimit']), (2, 256))
            legacy = {key: value for key, value in proof.items() if key != 'vfsBatchPathLimit'}
            for invalid in (legacy, {**legacy, 'schemaVersion': 1},
                            {**proof, 'vfsBatchPathLimit': 151}, {**proof, 'vfsBatchPathLimit': 257},
                            {**proof, 'vfsBatchPathLimit': True}):
                with self.subTest(proof=check.__name__, schema=invalid['schemaVersion'],
                                  limit=invalid.get('vfsBatchPathLimit')), self.assertRaises(ValueError):
                    check(invalid, state=state, target=target)

    def test_refusal_cannot_move_between_reserved_dispatches_plans_or_paths(self):
        run = '20261124-100432-f1e6d9'
        state = {'id': run, 'testProfile': PROFILE_DIR,
                 'configuration': {'vfs_pins': [{'path': UNWANTED, 'absent': True}]}}
        target = {'runId': run, 'operationId': 'reservation-one', 'bridgePort': 8910, 'context': CONTEXT,
                  'observedAt': time.time() - 1}
        reply = observation()
        row = {'path': UNWANTED, 'status': 'archive-member', 'winner': 'Subject', 'origins': ['Subject'],
               'real': None, 'archive': 'Subject.bsa', 'sha256': None}
        reply.update(count=1, complete=False, files=[row])
        request = Mock(return_value=reply)
        with self.assertRaises(launch_vfs.VfsRefused) as refused:
            launch_vfs.capture(state, target, {'vfsBatchVerification': True}, token='test-only',
                               deadline=time.monotonic() + 5, request=request)
        request.assert_called_once()
        proof = refused.exception.proof
        self.assertEqual(launch_vfs.require_refusal(proof, state=state, target=target), [row])
        with self.assertRaises(ValueError):
            launch_vfs.require_proof(proof, state=state, target=target)
        for key, value in {'runId': 'foreign-run', 'operationId': 'reservation-two', 'bridgePort': 8938,
                           'observedAt': target['observedAt'] - 1, 'planSha256': '0' * 64}.items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                launch_vfs.require_refusal({**proof, key: value}, state=state, target=target)
        for field, value in (('path', 'Different.xml'), ('winner', 'Different Mod'), ('sha256', 'a' * 64)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                launch_vfs.require_refusal({**proof, 'files': [{**row, field: value}]}, state=state, target=target)
        diverged = deepcopy(proof)
        diverged['snapshot']['observations']['after']['modCount'] += 1
        with self.assertRaises(ValueError):
            launch_vfs.require_refusal(diverged, state=state, target=target)
