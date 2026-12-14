"""Declarative bounded test steps with explicit assertions and saved observations."""
import time
from pathlib import Path
import json
import math
import re

VR_PROBE_KINDS = ('vr-hand-probe', 'vr-mobility-probe')

READ_ONLY_SUBJECT_CALLS = frozenset({
    ('CLAWDistributionNative', 'GetStatus'),
    ('CLAWDistributionNative', 'GetAppliedCoatPattern'),
    ('CLAWDistributionNative', 'GetCoatPatternStatus'),
    ('CLAWDistributionNative', 'GetCoatSurfaceAuditChunks'),
})
_STOCK_PAPYRUS_GETTERS = {('Actor', 'GetRace'): 'Race', ('GlobalVariable', 'GetValue'): 'float'}


def _form_id(value):
    return (type(value) is str and re.fullmatch(r'0x[0-9a-fA-F]{1,8}', value) is not None
            and int(value, 16) > 0)


def _stock_papyrus_reply_type(step):
    if (step.get('tool') != 'papyrus' or step.get('poll') is not True
            or step.get('guardWorld') is not True):
        return None
    args = step.get('args', {})
    target = args.get('self')
    if (args.get('action') != 'call' or args.get('args') != []
            or set(args) - {'action', 'script', 'function', 'args', 'self', 'timeoutMs'}
            or type(target) is not dict or set(target) != {'form'} or not _form_id(target['form'])):
        return None
    timeout = args.get('timeoutMs', 1000)
    if type(timeout) is not int or not 1 <= timeout <= 12000:
        return None
    signature = (args.get('script'), args.get('function'))
    if all(type(part) is str for part in signature):
        return _STOCK_PAPYRUS_GETTERS.get(signature)
    return None


def _incomplete_stock_papyrus_reply(step, reply):
    expected = _stock_papyrus_reply_type(step)
    if expected is None:
        return None
    if type(reply) is not dict or reply.get('called') is not True:
        return 'called'
    if reply.get('returnedType') != expected:
        return 'returnedType'
    value = reply.get('returned')
    if expected == 'Race':
        if type(value) is not dict or not _form_id(value.get('formId')):
            return 'returned.formId'
    elif not result_type(value, 'number'):
        return 'returned'
    return None


def validate(scenario):
    """Reject malformed or observation-only tests before launching or mutating files."""
    if not isinstance(scenario, dict) or type(scenario.get('schemaVersion')) is not int or scenario['schemaVersion'] != 1:
        raise ValueError('Unsupported scenario schema')
    if 'cell' in scenario and (not isinstance(scenario['cell'], str) or not re.fullmatch(r'[A-Za-z0-9_]+', scenario['cell'])):
        raise ValueError('Initial cell needs a safe editor id')
    if 'requireSaveCustody' in scenario and type(scenario['requireSaveCustody']) is not bool:
        raise ValueError('requireSaveCustody must be boolean')
    if 'allowBackgroundVR' in scenario and (type(scenario['allowBackgroundVR']) is not bool or scenario.get('kind') not in VR_PROBE_KINDS):
        raise ValueError('allowBackgroundVR is a boolean option for physical VR probes only')
    fixture = scenario.get('fixture')
    if 'startMode' in scenario and scenario['startMode'] != 'new-game':
        raise ValueError('Unsupported initial startMode')
    if scenario.get('startMode') == 'new-game' and fixture is not None:
        raise ValueError('New Game cannot load a save fixture')
    if fixture is not None:
        if (not isinstance(fixture, dict) or not isinstance(fixture.get('saveStem'), str)
                or not re.fullmatch(r'[A-Za-z0-9_-]+', fixture['saveStem'])
                or any(not isinstance(fixture.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', fixture[key])
                       for key in ('essSha256', 'skseSha256'))):
            raise ValueError('Fixture needs safe saveStem and pinned ESS/SKSE hashes')
    kind = scenario.get('kind')
    if 'pickupBindingMode' in scenario:
        if kind != 'vr-mobility-probe' or scenario['pickupBindingMode'] != 'direct-vive-primary':
            raise ValueError('Explicit direct Vive activation requires the VR mobility probe')
        if scenario.get('controllerJumpRequired') is not False:
            raise ValueError('Direct Vive activation occupies the diagnostic jump pulse; set controllerJumpRequired:false')
    post_steps = scenario.get('postSteps', [])
    if not isinstance(post_steps, list) or (post_steps and kind not in VR_PROBE_KINDS):
        raise ValueError('Nonempty postSteps require a VR hand or mobility probe')
    if kind in VR_PROBE_KINDS and scenario.get('steps', []) != []:
        raise ValueError(kind + ' cannot execute declarative steps before the probe; use postSteps')
    if post_steps:
        validate({'schemaVersion': 1, 'steps': post_steps})
    if kind == 'vr-mobility-probe':
        if not re.fullmatch(r'[A-Za-z0-9_]+', scenario.get('cell', '')):
            raise ValueError('Mobility probe needs a safe cell editor id')
        for key in ('physicalGrab', 'observer', 'keyboardDiagnostics', 'controllerJumpRequired', 'recordPickupInput', 'recordPickupHandlers', 'activationHandFixture', 'activationHandStartupFixture'):
            if key in scenario and type(scenario[key]) is not bool:
                raise ValueError(key + ' must be boolean')
        if scenario.get('activationHandStartupFixture') and not scenario.get('activationHandFixture'):
            raise ValueError('Startup activation fixture requires explicit activationHandFixture')
        return
    if kind == 'vr-hand-probe':
        if not re.fullmatch(r'[A-Za-z0-9_]+', scenario.get('cell', '')):
            raise ValueError('Hand probe needs a safe cell editor id')
        if scenario.get('button', 'grip') not in ('grip', 'trigger'):
            raise ValueError('Unsupported physical controller button')
        return
    steps = scenario.get('steps')
    if not isinstance(steps, list) or not steps:
        raise ValueError('Scenario needs nonempty steps')
    assertion_count = 0
    for step in steps:
        if (not isinstance(step, dict) or not isinstance(step.get('name'), str) or not step['name']
                or not isinstance(step.get('tool'), str) or not step['tool']):
            raise ValueError('Each step needs a name and tool')
        if not isinstance(step.get('args', {}), dict):
            raise ValueError('Step args must be an object')
        validate_refs(step.get('args', {}))
        timeout = step.get('timeout', 20)
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 180:
            raise ValueError('Step timeout must be finite and within (0, 180]')
        if 'poll' in step and type(step['poll']) is not bool:
            raise ValueError('Step poll must be boolean')
        if 'guardWorld' in step and (type(step['guardWorld']) is not bool
                                     or step.get('poll') is not True or step['tool'] == 'test-extension'):
            raise ValueError('guardWorld requires an ordinary read-only polling step')
        rules = step.get('assert', [])
        if not isinstance(rules, list):
            raise ValueError('Step assertions must be a list')
        if not rules and (step.get('observe') is not True or step.get('poll')):
            raise ValueError('A step needs assertions, or explicit non-polling observe:true')
        for rule in rules:
            _validate_assertion(rule)
        if 'requireEvidence' in step:
            prerequisites = step['requireEvidence']
            if type(prerequisites) is not list or not 1 <= len(prerequisites) <= 16:
                raise ValueError('requireEvidence needs 1..16 observation prerequisites')
            for rule in prerequisites:
                _validate_assertion(rule)
                if set(rule) - _ASSERTION_OPERATORS - {'path'} or len(rule.get('path', '')) > 256:
                    raise ValueError('Invalid requireEvidence rule fields or path length')
        if step['tool'] != 'driver':
            assertion_count += len(rules)
        if step['tool'] == 'driver':
            validate_driver(step.get('args', {}))
        if step['tool'] == 'platform':
            from .platform import validate as validate_platform
            validate_platform(step.get('args', {}))
        if step['tool'] == 'native14':
            from .native14_live import validate_request
            validate_request(step.get('args', {}))
        if step['tool'] == 'test-extension':
            from .test_extension import validate_step
            validate_step(step)
        if step.get('poll') and step['tool'] != 'test-extension':
            args = step.get('args', {})
            readonly = (step['tool'] == 'driver' and args.get('action') == 'status') or step['tool'] == 'inspect' or (step['tool'] == 'menu' and args.get('action') in ('list', 'describe')) or (step['tool'] == 'input' and args.get('action') in ('status', 'capabilities'))
            if step['tool'] == 'platform':
                from .platform import READS
                readonly = step.get('args', {}).get('operation') in READS
            if step['tool'] == 'papyrus':
                signature = (args.get('script'), args.get('function'))
                readonly = (_stock_papyrus_reply_type(step) is not None or
                            (args.get('action') == 'call' and all(type(part) is str for part in signature)
                             and signature in READ_ONLY_SUBJECT_CALLS))
            if step['tool'] == 'native14':
                if (set(step.get('args', {})) & {'tag', 'baseline', 'haptics'} or
                        step.get('args', {}).get('transition', 'same-context') != 'same-context'):
                    raise ValueError('Polling native14 cannot create tags or consume a named transition/interval')
                readonly = True
            if not readonly:
                raise ValueError('Polling is limited to known read-only inspection/status tools')
    if not assertion_count:
        raise ValueError('Observation-only or driver-publication-only scenario cannot establish a passing test')


_ASSERTION_OPERATORS = {'equals', 'contains', 'min', 'max', 'exists', 'type'}


def _validate_assertion(rule):
    if not isinstance(rule, dict):
        raise ValueError('Each assertion must be an object')
    if len(_ASSERTION_OPERATORS.intersection(rule)) != 1 or not isinstance(rule.get('path', ''), str):
        raise ValueError('Assertion needs exactly one operator and a string path')
    if 'exists' in rule and type(rule['exists']) is not bool:
        raise ValueError('exists assertion needs a boolean')
    if 'type' in rule and (type(rule['type']) is not str or rule['type'] not in RESULT_TYPES):
        raise ValueError('Unsupported returned JSON type assertion')
    for operator in ('min', 'max'):
        if operator in rule and not result_type(rule[operator], 'number'):
            raise ValueError(operator + ' assertion needs a finite number')


def field(value, path):
    for part in path.split('.') if path else []:
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def check(value, rule):
    actual = field(value, rule.get('path', ''))
    if 'type' in rule:
        return result_type(actual, rule['type'])
    if 'equals' in rule:
        return json_equal(actual, rule['equals'])
    if 'contains' in rule:
        if isinstance(actual, list):
            return any(json_equal(item, rule['contains']) for item in actual)
        return rule['contains'] in actual
    if 'min' in rule:
        return type(actual) in (int, float) and math.isfinite(actual) and actual >= rule['min']
    if 'max' in rule:
        return type(actual) in (int, float) and math.isfinite(actual) and actual <= rule['max']
    if 'exists' in rule:
        return (actual is not None) == rule['exists']
    raise ValueError('Assertion needs equals, contains, min, max, exists or type')


RESULT_TYPES = frozenset(('null', 'boolean', 'integer', 'number', 'string', 'array', 'object',
                          'boolean[]', 'integer[]', 'number[]', 'string[]'))


def result_type(value, expected):
    """JSON return types, not Papyrus declaration or mutation-effect evidence."""
    if type(expected) is not str or expected not in RESULT_TYPES:
        raise ValueError('Unsupported returned JSON type assertion')
    if expected.endswith('[]'):
        return type(value) is list and all(result_type(item, expected[:-2]) for item in value)
    if expected == 'number':
        if type(value) not in (int, float):
            return False
        try:
            return math.isfinite(value)
        except OverflowError:
            return False
    return type(value) is {'null': type(None), 'boolean': bool, 'integer': int, 'string': str,
                           'array': list, 'object': dict}[expected]


def json_equal(actual, expected):
    """JSON booleans are distinct from numbers, also inside containers."""
    if type(actual) is bool or type(expected) is bool:
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, dict) or isinstance(expected, dict):
        return (isinstance(actual, dict) and isinstance(expected, dict)
                and actual.keys() == expected.keys()
                and all(json_equal(actual[key], expected[key]) for key in actual))
    if isinstance(actual, list) or isinstance(expected, list):
        return (isinstance(actual, list) and isinstance(expected, list)
                and len(actual) == len(expected)
                and all(json_equal(a, e) for a, e in zip(actual, expected)))
    return actual == expected


def retryable_observer_read(step, error):
    from .runner import ToolError
    args = step.get('args', {})
    return (isinstance(error, ToolError) and error.tool == 'inspect' and
            step.get('poll') is True and step.get('tool') == 'inspect' and
            args.get('kind') == 'world_observer' and
            args.get('action', 'snapshot') == 'snapshot' and
            error.args_value.get('kind') == 'world_observer' and
            error.args_value.get('action', 'snapshot') == 'snapshot' and
            error.result.get('ok') is False and
            error.result.get('outcome') == 'abandoned_before_start')


def execute(session, scenario):
    kind = scenario.get('kind')
    if kind in VR_PROBE_KINDS:
        if kind == 'vr-mobility-probe':
            from .mobility_probe import execute as probe
        else:
            from .vr_probe import execute as probe
        probe(session, scenario)
        if scenario.get('postSteps'):
            session.state['postStepsActive'] = True
            session.save()
            try:
                execute(session, {'schemaVersion': 1, 'steps': scenario['postSteps']})
            finally:
                session.state['postStepsActive'] = False
                session.save()
        return
    from .restart_budget import step_identity
    from .scenario_evidence import StepReceipt

    section = 'postSteps' if session.state.get('postStepsActive') else 'steps'
    for index, step in enumerate(scenario['steps']):
        identity = step_identity(section, index, step)
        session.state['activeScenarioStep'] = identity
        with StepReceipt(session, identity, step) as evidence:
            _execute_step(session, step, evidence)
        if section == 'steps':
            from .boundary_collection import after_step
            after_step(session, index, step)


def _execute_step(session, step, evidence):
    from .scenario_evidence import ObservationUnavailable

    name = step['name']
    timeout = float(step.get('timeout', 20))
    session.phase('scenario: ' + name, timeout + 15)
    end = time.monotonic() + timeout
    inspect_dependencies = session.state.get('configuration', {}).get('inspect_dependencies')
    if inspect_dependencies:
        from .inspect_dependencies import require as require_inspect_dependencies
        require_inspect_dependencies(session, end)
    result = None
    unsatisfied = None
    world = None
    guard_world = step.get('guardWorld') is True

    def record_check(status, **metadata):
        check_record = {'name': name, 'result': status, 'observation': result, **metadata}
        if evidence.poll_summary is not None:
            check_record['pollSummary'] = dict(evidence.poll_summary)
        session.state['checks'].append(check_record)
        session.save()

    def fail(reason, kind, assertion_path=None):
        step_failure = {'step': session.state['activeScenarioStep'], 'kind': kind}
        if assertion_path is not None:
            step_failure['assertionPath'] = assertion_path
        session.state['scenarioStepFailure'] = step_failure
        evidence.failure = {key: value for key, value in step_failure.items() if key != 'step'}
        evidence.failure['diagnostic'] = reason
        record_check('failed', reason=reason, failureKind=kind)

    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            if unsatisfied is None:
                fail('Step deadline exceeded before request', 'deadline_exceeded')
            else:
                kind, assertion_path = unsatisfied
                if kind == 'assertion_failed':
                    fail('Expected state was not observed by the polling deadline', 'assertion_timeout', assertion_path)
                else:
                    fail('Assertion evidence was unavailable at the polling deadline', kind, assertion_path)
            raise TimeoutError('Step deadline exceeded: ' + name)
        evidence.attempt += 1
        try:
            if guard_world:
                world = _poll_checkpoint(session, end, world)
                remaining = end - time.monotonic()
            if uses_probe_reference(step.get('args', {})):
                session.validate_probe_reference(timeout=min(remaining, 3))
                remaining = end - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Step deadline exceeded during reference validation')
            if step['tool'] == 'platform':
                result = scenario_platform_call(session, step, remaining, end)
            elif step['tool'] == 'test-extension':
                from .test_extension import execute as execute_extension
                result = execute_extension(session, step, end)
            else:
                args = resolve_args(step.get('args', {}), session.state)
                if step['tool'] == 'inspect' and isinstance(args.get('kind'), str) and args['kind'] in (inspect_dependencies or {}):
                    from .inspect_dependencies import observe
                    result = observe(session, args, end)
                else:
                    result = session.tool(step['tool'], args, timeout=min(remaining, 12), deadline=end)
            evidence.received(result)
            if guard_world:
                world = _poll_checkpoint(session, end, world)
            missing = _incomplete_stock_papyrus_reply(step, result)
            if missing is not None:
                raise ObservationUnavailable(missing, 'Stock Papyrus getter did not return a typed observation')
        except Exception as error:
            from .runner import ToolError
            if isinstance(error, ToolError):
                result = error.result
                evidence.received(result)
            if retryable_observer_read(step, error):
                remaining = end - time.monotonic()
                if remaining <= 0:
                    fail('Observer read abandoned at or after step deadline', 'deadline_exceeded')
                    raise TimeoutError('Step deadline exceeded: ' + name) from error
                unsatisfied = None
                session.log('scenario-read-retry', step=name, result=result,
                            remainingSeconds=remaining, reason='abandoned_before_start')
                time.sleep(min(1, remaining))
                continue
            if isinstance(error, ObservationUnavailable):
                fail(str(error), 'evidence_unavailable', error.path)
            else:
                fail('Tool request failed: ' + str(error),
                     'deadline_exceeded' if isinstance(error, TimeoutError) else 'tool_execution_failed')
            raise
        # Even an affirmative response is not timely evidence if it arrives
        # after the absolute step deadline. Never accept it or retry mutation.
        if time.monotonic() > end:
            fail('Step response arrived after deadline', 'deadline_exceeded')
            raise TimeoutError('Step response arrived after deadline: ' + name)
        evidence.observe_poll()
        unsatisfied = first_step_failure(result, step)
        if unsatisfied is None:
            break
        if not step.get('poll') or step['tool'] == 'test-extension':
            kind, assertion_path = unsatisfied
            reason = ('Returned-state assertion failed' if kind == 'assertion_failed'
                      else 'Required assertion evidence is unavailable')
            fail(reason, kind, assertion_path)
            summary = 'Assertion failed' if kind == 'assertion_failed' else reason
            raise AssertionError(f'{summary}: {name}')
        time.sleep(min(1, max(0, end - time.monotonic())))
    evidence.complete(result, bool(step.get('assert')))
    record_check('passed' if step.get('assert') else 'observed')


def _poll_checkpoint(session, deadline, previous):
    from .initial_world import guard_checkpoint
    from .platform import Backend
    from .runner import fence_devbench, native, request
    from .scenario_evidence import ObservationUnavailable

    backend = Backend(session, deadline)
    try:
        with fence_devbench(session) as port:
            game = session.state.get('game')
            health = request(port, 'api/health', timeout=min(3, backend.remaining()))
            if (not isinstance(game, dict) or not game.get('birth') or not native.alive(game)
                    or not isinstance(health, dict) or health.get('pid') != game.get('pid')):
                raise ValueError('World event listener does not match the owned game')
            current = guard_checkpoint(backend)
            if not native.alive(game):
                raise ValueError('Owned game exited during world event check')
        if previous is not None and (
                current['cursor'] < previous['cursor']
                or any(current[key] != previous[key] for key in ('game', 'port', 'worldGeneration', 'transitionKey'))):
            raise ValueError('Owned world changed during polling')
        backend.remaining()
    except TimeoutError:
        raise
    except (OSError, RuntimeError, ValueError) as error:
        raise ObservationUnavailable('world', str(error)) from error
    return current


def first_unsatisfied(value, rules):
    for rule in rules:
        path = rule.get('path', '')
        try:
            if ('min' in rule or 'max' in rule) and not result_type(field(value, path), 'number'):
                return 'evidence_unavailable', path
            if not check(value, rule):
                return 'assertion_failed', path
        except (KeyError, IndexError, TypeError, ValueError):
            return 'evidence_unavailable', path
    return None


def first_step_failure(value, step):
    if step.get('tool') == 'test-extension':
        from . import inspect_series
        from .scenario_evidence import ObservationUnavailable
        if step.get('poll') is True:
            return inspect_series.subject_failure(value, step)
        if 'subjectSampling' in step.get('args', {}):
            raw = value.get('result') if type(value) is dict else None
            try:
                inspect_series.project_witness(raw, None, inspect_series.subject_witness(step))
            except ObservationUnavailable as error:
                return 'evidence_unavailable', error.path
    missing = _incomplete_stock_papyrus_reply(step, value)
    if missing is not None:
        return 'evidence_unavailable', missing
    missing = first_unsatisfied(value, step.get('requireEvidence', []))
    if missing is not None:
        return 'evidence_unavailable', missing[1]
    return first_unsatisfied(value, step.get('assert', []))


def scenario_platform_call(session, step, remaining, deadline):
    """Give standard scenarios the same once-only domain identity as operator calls.

    The domain persists its own mutation intent before dispatch. Re-entering the
    same frozen step yields the same ID, so an uncertain mutation cannot acquire
    a new identity and be replayed. This is not a retry/permission mechanism.
    """
    from .restart_budget import digest
    if 'activeSemanticCommandId' in session.state:
        raise ValueError('A scenario cannot replace an active semantic command')
    identity = session.state.get('activeScenarioStep')
    if not isinstance(identity, dict):
        raise ValueError('A scenario platform call requires its frozen step identity')
    command_id = 'scenario-' + digest(identity)
    session.state['activeSemanticCommandId'] = command_id
    primary_error = None
    try:
        session.save()
        return session.tool('platform', resolve_args(step.get('args', {}), session.state),
                            timeout=min(remaining, 12), deadline=deadline)
    except BaseException as error:
        primary_error = error
        raise
    finally:
        session.state.pop('activeSemanticCommandId', None)
        try:
            session.save()
        except Exception as cleanup_error:
            if primary_error is None:
                raise
            primary_error.add_note('Semantic scope cleanup save also failed: ' + str(cleanup_error))


def resolve_args(value, state):
    """Explicit typed state lookup; no interpolation, expressions or arbitrary code."""
    if isinstance(value, dict):
        if set(value) == {"$state"}:
            path = value["$state"]
            # Only explicitly documented scenario output may be referenced.
            if path not in ("probeObject", "id"):
                raise ValueError("Unsupported state reference: " + str(path))
            if path == 'probeObject' and state.get('probeObjectLive') is False:
                raise ValueError('Probe reference was deleted or invalidated by a world change')
            return state[path]
        return {k: resolve_args(v, state) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_args(v, state) for v in value]
    return value


def validate_driver(args):
    action = args.get('action')
    if action in ('status', 'release'):
        if set(args) != {'action'}:
            raise ValueError('Driver status/release take action only')
        return
    if action != 'publish' or set(args) != {'action', 'frame', 'holdSeconds'}:
        raise ValueError('Driver publish needs action, full frame, holdSeconds')
    duration = args['holdSeconds']
    if type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= 30:
        raise ValueError('Driver holdSeconds must be finite in (0, 30]')
    frame = args['frame']
    if not isinstance(frame, dict) or any(role not in frame for role in ('hmd', 'left', 'right')):
        raise ValueError('Driver publish requires HMD and both controllers')
    from .hardware import quaternion
    for role in ('hmd', 'left', 'right'):
        matrix = frame[role].get('matrix', [])
        if len(matrix) != 12 or any(type(v) not in (int, float) or not math.isfinite(v) for v in matrix):
            raise ValueError('Driver matrix needs twelve finite values')
        quaternion(matrix)
        if role != 'hmd':
            controller = frame[role].get('controller', {})
            if any(type(controller.get(k)) is not int or not 0 <= controller[k] < 2**64 for k in ('pressed', 'touched')):
                raise ValueError('Driver masks must be unsigned 64-bit')
            axes = controller.get('axes', [])
            if len(axes) != 5 or any(not isinstance(pair, list) or len(pair) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1 for v in pair) for pair in axes):
                raise ValueError('Driver axes need five finite pairs in [-1, 1]')


def validate_refs(value):
    if isinstance(value, dict):
        if '$state' in value:
            if set(value) != {'$state'} or value['$state'] not in ('probeObject', 'id'):
                raise ValueError('State references must be exact objects for probeObject or id')
        else:
            for child in value.values():
                validate_refs(child)
    elif isinstance(value, list):
        for child in value:
            validate_refs(child)


def uses_probe_reference(value):
    if isinstance(value, dict):
        return value == {'$state': 'probeObject'} or any(uses_probe_reference(child) for child in value.values())
    if isinstance(value, list):
        return any(uses_probe_reference(child) for child in value)
    return False
