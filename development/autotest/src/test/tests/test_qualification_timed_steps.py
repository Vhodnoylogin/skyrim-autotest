"""Mixed full-cycle receipt stitching with a timed appendix and owned shutdown."""

import json
from pathlib import Path
from tools.source_layout import MAIN
import re
from tempfile import TemporaryDirectory
import time
import unittest

from skyrim_autotest import qualification_steps, qualification_timing
from skyrim_autotest.restart_budget import digest, step_identity
from skyrim_autotest.scenario_evidence import StepReceipt

import test_qualification_steps as standard


class QualificationTimedStepsTests(unittest.TestCase):
    def archive(self, edition):
        scenario, options, _ = standard.QualificationStepTests.example_archive(self, edition, endpoint=True)
        state = options['qualification_state']
        section = 'steps' if edition == 'se' else 'postSteps'
        game = options['modules']['game']
        world = options['saves']['ownedCheckpoint']['afterGeneration']
        native_source = (MAIN / 'native/examples/OwnedTimedActionExample.cpp')
        descriptor, = re.findall(r'R"json\((.*?)\)json"', native_source.read_text(encoding='utf-8'), re.DOTALL)
        schema = json.loads(descriptor)['inputSchema']
        image = {**next(iter(options['modules']['images'].values())),
                 'path': 'C:/archived/' + qualification_timing.TIMED_DLL, 'sha256': '8' * 64}
        exports, steps, _ = qualification_timing.inputs(schema, image['sha256'])
        scenario[section].extend(steps)
        manifest_sha = 'b' * 64
        actor = {'tag': 'TimedAlphaNpc', 'reference': '0xFF000001', 'base': qualification_timing.TIMED_BASE,
                 'creationId': 'a' * 32, 'incarnation': {'sessionId': 'example', 'loadGeneration': 2,
                                                         'runtimeHandle': 71}}
        for index, step in enumerate(steps, start=2):
            receipt = StepReceipt(self.session, step_identity(section, index, step), step)
            identity = {'extension': qualification_timing.TIMED_EXTENSION, 'version': qualification_timing.VERSION,
                        'operation': step['args']['operation'], 'abiVersion': 1}
            state['testExtensionPlan'][f'{section}:{index}'] = {
                **identity, 'step': receipt.identity, 'manifestSha256': manifest_sha,
                'export': exports[identity['operation']]}
            evidence = {'runId': standard.RUN, 'scenarioSha256': standard.SCENARIO_SHA, 'manifestSha256': manifest_sha,
                        'gameEdition': edition, 'game': game, 'worldGeneration': world, 'port': standard.PORT,
                        'step': receipt.identity, 'phase': 'playable-steps'}
            with receipt:
                receipt.attempt = 1
                self.session.log('test-extension-intent', extension=identity, evidence=evidence)
                result = {}
                if index == 2:
                    position = [10.0, 20.0, 30.0]
                    result = {'fixture': {'tag': actor['tag'], 'status': 'created', 'creationId': actor['creationId']},
                              'actor': {'reference': actor['reference'], 'base': actor['base'], 'loaded3D': True},
                              'incarnation': actor['incarnation'], 'placement': {'position': position}}
                    self.session.log('interactive-fixture-created', **actor, position=position, atomicSnapshot=False)
                elif index == 3:
                    result = {'actor': {'alpha': 1.0}}
                elif index == 5:
                    result = {'convergence': {'status': 'matched'}}
                    evidence = {**evidence, 'effectWitness': {
                        'afterValue': 1.0, 'producerTiming': {'durationNs': qualification_timing.DURATION_NS}}}
                self.session.log('test-extension-returned', extension=identity, evidence=evidence)
                raw = {'extension': identity, 'evidence': evidence, 'result': result}
                receipt.received(raw)
                receipt.complete(raw, asserted=bool(step.get('assert')))

        command = 'window-close' if edition == 'se' else 'qqq'
        quit_request = {'game': game, 'command': command, 'startedMonotonic': time.monotonic()}
        state['gracefulGameExit'] = quit_request
        self.session.log('graceful-game-exit-request', **quit_request, status='request-intent', requestAttempted=False)
        state['testExtensionPlanSha256'] = digest(state['testExtensionPlan'])
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_text(encoding='utf-8').splitlines()]
        for row in rows:
            if row['kind'] == 'test-extension-admitted':
                row['planSha256'] = state['testExtensionPlanSha256']
                row['bindings'][qualification_timing.BINDING_ID] = {}
                row['requiredModuleImages'] = {qualification_timing.TIMED_DLL.casefold(): image}
                row['observations'][qualification_timing.PROVIDER] = {'module': image, 'inputSchemaSha256': digest(schema)}
        return scenario, options, actor, journal, rows

    def test_mixed_archive_binds_spawn_and_shutdown_in_both_editions(self):
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition), TemporaryDirectory() as directory:
                self.directory = Path(directory)
                self.session = standard.EvidenceSession(self.directory)
                scenario, options, actor, journal, rows = self.archive(edition)

                def verify(records):
                    journal.write_text(''.join(json.dumps(row) + '\n' for row in records), encoding='utf-8')
                    return qualification_steps.verify(self.directory, scenario, standard.RUN,
                                                      scenario_sha256=standard.SCENARIO_SHA, **options)

                result = verify(rows)
                fixture = result['timedFixture']
                self.assertEqual(fixture['actor'], actor)
                self.assertEqual(fixture['index'], 2)
                self.assertEqual(result['count'], 6)
                self.assertLess(fixture['creationLine'], fixture['returnedLine'])
                self.assertLess(result['steps'][-1]['journal']['returnedLine'], fixture['quitRequestLine'])
                altered = [dict(row, reference='0xFF000002') if row['kind'] == 'interactive-fixture-created' else row
                           for row in rows]
                with self.assertRaisesRegex(ValueError, 'differs from the original scoped creation row'):
                    verify(altered)
                with self.assertRaisesRegex(ValueError, 'continues after the owned quit request'):
                    verify([rows[-1], *rows[:-1]])
                with self.assertRaisesRegex(ValueError, 'lacks the original owned quit request'):
                    verify(rows[:-1])
                altered = [dict(row, bindings={}) if row['kind'] == 'test-extension-admitted' else row for row in rows]
                with self.assertRaisesRegex(ValueError, 'changed the declared extension admission participants'):
                    verify(altered)
