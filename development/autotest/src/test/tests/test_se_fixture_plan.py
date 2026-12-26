"""Pure declarations only: no manager, native endpoint, process or game."""

from copy import deepcopy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tools.source_layout import MAIN
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, editions, runner, se_fixture_plan
from skyrim_autotest.se_gameplay import MAX_FIXTURE_TAGS


def create(tag, combat=True):
    request = {'domain': 'se-gameplay', 'action': 'create-combat-fixture' if combat else 'create-pickup-fixture',
               'distanceGameUnits': 80}
    if combat:
        request.update(actorTag=tag, base={'plugin': 'Skyrim.esm', 'localId': '013475'})
    else:
        request.update(referenceTag=tag, item={'plugin': 'Skyrim.esm', 'localId': '01397E', 'type': 'WEAP'})
    return {'name': 'Create ' + tag, 'tool': 'platform',
            'args': {'operation': 'object.perform', 'request': request},
            'assert': [{'path': 'fixture.created', 'equals': True}]}


def attack(tag):
    return {'name': 'Attack ' + tag, 'tool': 'platform',
            'args': {'operation': 'input.perform', 'request': {
                'domain': 'se-gameplay', 'action': 'attack', 'actorTag': tag, 'durationSeconds': .05}},
            'assert': [{'path': 'combat.attackInputs', 'equals': 1}]}


def world_action(action):
    return {'name': action, 'tool': 'platform', 'args': {'operation': 'input.perform',
            'request': {'action': action, 'saveTag': 'checkpoint', 'scope': 'owned-disposable-profile'}},
            'observe': True}


def scenario(*steps):
    return {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': list(steps)}


class ExactConfirmationTests(unittest.TestCase):
    def test_one_attempt_persisted_before_reply_and_never_replayed(self):
        from skyrim_autotest.fixture_confirmation import confirm_pending_fixture
        from unittest.mock import Mock
        import time
        policy = dict(bodyText='Load?', buttons=['Yes', 'No'], index=0)
        for receipt in ({'queued': True, 'index': False}, {'queued': True, 'index': 0.0},
                        {'queued': True, 'index': 0, 'action': 'cancel'}, TimeoutError('reply lost'),
                        {'queued': True, 'index': 0}):
            with self.subTest(receipt=receipt), patch('skyrim_autotest.se_startup.pinned_owned_fixture', return_value=True):
                game, fixture = {'pid': 7}, {'file': 'fixture.ess'}
                config = dict(game_edition='se', allow_owned_save_load=True, owned_fixture_confirmation=policy)
                intent = dict(game=game, fixture=fixture, requestAttempted=True, acknowledged=True)
                session = Mock(state=dict(game=game, configuration=config, scenario=dict(fixture=fixture),
                                          initialWorldTransition=dict(mode='fixture', completed=False, beforeGame=game),
                                          initialFixtureLoadIntent=intent))
                persisted, attempts = [], []
                session.save.side_effect = lambda: persisted.append(deepcopy(session.state))

                def tool(name, args, **limits):
                    self.assertEqual(name, 'menu')
                    if args['action'] == 'accept':
                        self.assertTrue(persisted[-1]['initialFixtureConfirmation']['requestAttempted'])
                        self.assertFalse(persisted[-1]['initialFixtureConfirmation']['acknowledged'])
                        attempts.append(args)
                        if isinstance(receipt, Exception):
                            raise receipt
                        return receipt
                    return dict(policy, messageBoxOpen=True)

                session.tool.side_effect = tool
                deadline = time.monotonic() + 5
                if isinstance(receipt, dict) and type(receipt['index']) is int and 'action' not in receipt:
                    self.assertTrue(confirm_pending_fixture(session, deadline))
                    self.assertTrue(persisted[-1]['initialFixtureConfirmation']['acknowledged'])
                else:
                    with self.assertRaises((ValueError, TimeoutError)):
                        confirm_pending_fixture(session, deadline)
                    self.assertFalse(persisted[-1]['initialFixtureConfirmation']['acknowledged'])
                session.state = persisted[-1]
                self.assertFalse(confirm_pending_fixture(session, deadline))
                self.assertEqual(attempts, [dict(action='accept', index=0)])


class SEFixturePlanTests(unittest.TestCase):
    def test_shared_pickup_and_combat_budget_is_projected_without_mutating_the_plan(self):
        value = scenario(create('item', False), create('first'), attack('first'), create('unused'))
        original = deepcopy(value)
        report = se_fixture_plan.plan(value)
        self.assertEqual(report['scope'], 'one-fresh-executor-attempt')
        self.assertEqual(report['maxFixtureTags'], MAX_FIXTURE_TAGS)
        self.assertEqual(report['plannedFixtureTags'], 3)
        self.assertEqual(report['remainingFixtureTags'], MAX_FIXTURE_TAGS - 3)
        self.assertEqual(report['plannedAttacks'], 1)
        self.assertEqual(report['maxAttacksPerCombatTag'], 1)
        self.assertEqual(report['unusedCurrentWorldCombatTags'], ['unused'])
        self.assertFalse(report['testingPerformed'])
        self.assertEqual(value, original)

    def test_exact_fixture_bound_is_valid_and_the_next_creation_is_refused(self):
        values = [create('target-' + str(i)) for i in range(MAX_FIXTURE_TAGS)]
        self.assertEqual(se_fixture_plan.plan(scenario(*values))['remainingFixtureTags'], 0)
        with self.assertRaisesRegex(ValueError, f'maxFixtureTags={MAX_FIXTURE_TAGS}'):
            se_fixture_plan.plan(scenario(*values, create('overflow')))

    def test_duplicate_creation_tags_across_fixture_types_remain_spent_after_load(self):
        for steps in ((create('same'), create('same')),
                      (create('same', False), create('same')),
                      (create('same'), world_action('load_game'), create('same'))):
            with self.subTest(steps=steps), self.assertRaisesRegex(ValueError, 'repeats creation tag'):
                se_fixture_plan.plan(scenario(*steps))

    def test_attack_requires_a_prior_combat_tag_and_can_only_be_planned_once(self):
        for steps, reason in (((attack('missing'),), 'earlier same-attempt combat'),
                              ((create('item', False), attack('item')), 'earlier same-attempt combat'),
                              ((create('once'), attack('once'), attack('once')), 'maxAttacksPerCombatTag=1')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                se_fixture_plan.plan(scenario(*steps))

    def test_load_and_restart_invalidate_targets_without_replenishing_tag_capacity(self):
        for action in ('load_game', 'restart_game'):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, 'invalidated by an owned load or restart'):
                    se_fixture_plan.plan(scenario(create('before'), world_action(action), attack('before')))
                value = scenario(create('before'), world_action(action), create('after'), attack('after'))
                report = se_fixture_plan.plan(value)
                self.assertEqual(report['plannedFixtureTags'], 2)
                self.assertEqual(report['remainingFixtureTags'], MAX_FIXTURE_TAGS - 2)
                self.assertEqual(report['plannedAttacks'], 1)
                self.assertEqual(report['unusedCurrentWorldCombatTags'], [])
                full = [create('target-' + str(i)) for i in range(MAX_FIXTURE_TAGS)]
                with self.assertRaisesRegex(ValueError, f'maxFixtureTags={MAX_FIXTURE_TAGS}'):
                    se_fixture_plan.plan(scenario(*full, world_action(action), create('extra')))

    def test_save_alone_does_not_invalidate_a_current_target(self):
        report = se_fixture_plan.plan(scenario(create('saved'), world_action('save_game'), attack('saved')))
        self.assertEqual(report['plannedAttacks'], 1)

    def test_other_supported_owned_load_routes_also_invalidate_old_targets(self):
        requests = ({'operation': 'object.perform', 'request': {
                        'action': 'restart_with_fixture_subject_settings', 'scope': 'owned-disposable-profile'}},
                    {'operation': 'object.perform', 'request': {
                        'domain': 'save-state', 'action': 'load-owned-disposable-once'}})
        for args in requests:
            step = {'tool': 'platform', 'args': args}
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, 'invalidated by an owned load or restart'):
                se_fixture_plan.plan(scenario(create('old'), step, attack('old')))

    def test_plugin_fixtures_raw_tools_and_interactive_settings_do_not_acquire_se_tags(self):
        value = scenario({'name': 'Independent plugin fixture', 'tool': 'fixture-npc',
                          'args': {'tag': 'plugin-owned', 'base': '0x00013475'}, 'observe': True},
                         {'name': 'Raw observation', 'tool': 'inspect', 'args': {'kind': 'scene'}, 'observe': True})
        report = editions.validate_scenario({'game_edition': 'se', 'interactive_session': {'future': 'commands'}},
                                           value, 'none', 'devbench')
        self.assertEqual(report['plannedFixtureTags'], 0)
        self.assertEqual(report['plannedAttacks'], 0)
        self.assertEqual(report['remainingFixtureTags'], MAX_FIXTURE_TAGS)
        self.assertIsNone(editions.validate_scenario({'game_edition': 'vr'},
                                                    {'kind': 'vr-hand-probe'}, 'file', 'driver'))

    def test_actual_packaged_examples_fit_the_same_retained_budget(self):
        examples = MAIN / 'skyrim_autotest' / 'examples'
        full = se_fixture_plan.plan(json.loads((examples / 'se-full-cycle.scenario.json').read_bytes()))
        self.assertEqual((full['plannedFixtureTags'], full['plannedAttacks']), (2, 1))
        self.assertEqual(full['remainingFixtureTags'], MAX_FIXTURE_TAGS - 2)
        self.assertEqual(full['unusedCurrentWorldCombatTags'], [])
        pickup = se_fixture_plan.plan(json.loads((examples / 'se-aim-pickup.scenario.json').read_bytes()))
        self.assertEqual((pickup['plannedFixtureTags'], pickup['plannedAttacks']), (1, 0))

    def config_check(self, value):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'scenario.json'
            path.write_text(json.dumps(value), encoding='utf-8')
            output = io.StringIO()
            with (patch.object(cli, 'load', return_value={'game_edition': 'se'}),
                  patch.object(cli, 'P', SimpleNamespace(runtime=root / 'runtime')),
                  patch.object(runner, 'configure'),
                  patch.object(runner, 'run', side_effect=AssertionError('No game')),
                  patch.object(runner.native, 'processes', side_effect=AssertionError('No process access')),
                  patch.object(se_fixture_plan, 'plan', wraps=se_fixture_plan.plan) as planned,
                  redirect_stdout(output)):
                code = cli.main(['--config', str(root / 'operator.json'), 'config-check', '--scenario', str(path)])
            return code, json.loads(output.getvalue()), planned.call_count

    def test_config_check_returns_the_single_edition_capacity_computation(self):
        code, report, calls = self.config_check(scenario(create('target'), attack('target')))
        self.assertEqual(code, 0)
        self.assertTrue(report['scenarioValid'])
        self.assertEqual(report['seFixtureBudget']['plannedAttacks'], 1)
        self.assertEqual(report['seFixtureBudget']['remainingFixtureTags'], MAX_FIXTURE_TAGS - 1)
        self.assertEqual(calls, 1)

    def test_config_check_refuses_impossible_attacks_before_any_live_operation(self):
        code, report, calls = self.config_check(scenario(create('target'), attack('target'), attack('target')))
        self.assertEqual(code, 2)
        self.assertEqual(report['result'], 'blocked')
        self.assertIn('maxAttacksPerCombatTag=1', report['reason'])
        self.assertEqual(calls, 1)


if __name__ == '__main__':
    unittest.main()
