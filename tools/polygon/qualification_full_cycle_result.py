"""Run the frozen executor's offline verifier against a native run archive."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

from qualification_full_cycle import TIMED_VARIANT, scenario_variant


_COMMON_PROOFS = {'executor-build', 'run-lifecycle', 'owned-launch', 'playable-world', 'loaded-modules',
                  'declared-gameplay', 'owned-and-original-saves', 'shutdown-and-restoration'}
_REQUIRED_PROOFS = {'se': _COMMON_PROOFS | {'inventory-movie-admission'},
                    'vr': _COMMON_PROOFS | {'vr-physical-gameplay'}}
_TIMED_PROOFS = {'dispatch-inputs', 'prelaunch-vfs', TIMED_VARIANT}


def _unique_object(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError('Duplicate archive verifier response key')
        value[key] = item
    return value


def _proof_checks(checks):
    return (isinstance(checks, list) and bool(checks) and all(
            isinstance(check, dict) and isinstance(check.get('name'), str) and bool(check['name'])
            and check.get('status') in ('verified', 'unverified') for check in checks)
            and len({check['name'] for check in checks}) == len(checks))


def _matches_variant(review, variant):
    if variant == 'base':
        return 'variant' not in review
    return variant == TIMED_VARIANT and review.get('variant') == variant


def verified(review, edition, run_id, scenario_sha256, *, variant='base', prelaunch_vfs=False):
    """Recognize complete native proof bound to the packet's exact identity."""
    if (edition not in ('se', 'vr') or not isinstance(run_id, str)
            or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}', run_id)
            or not isinstance(scenario_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', scenario_sha256)
            or not isinstance(review, dict) or type(review.get('schemaVersion')) is not int
            or review['schemaVersion'] != 1 or review.get('edition') != edition
            or review.get('runId') != run_id or review.get('scenarioSha256') != scenario_sha256
            or not _matches_variant(review, variant)
            or review.get('qualification') != 'verified' or not _proof_checks(review.get('checks'))):
        return False
    required = _REQUIRED_PROOFS[edition]
    if variant == TIMED_VARIANT:
        required = required | _TIMED_PROOFS
    elif prelaunch_vfs:
        required = required | {'prelaunch-vfs'}
    return ({check['name'] for check in review['checks']} == required
            and all(check['status'] == 'verified' for check in review['checks']))


def review_archive(plan, run_directory, run_id):
    configuration = plan['configuration']
    edition = configuration.get('game_edition')
    review = {'schemaVersion': 1, 'edition': edition, 'runId': run_id,
              'qualification': 'not-qualified', 'checks': []}
    executor = Path(plan['executor'])
    run_directory = Path(run_directory)
    variant = scenario_variant(edition, plan.get('scenario'))
    expected_hash = plan.get('scenarioSha256')
    if (variant is None or not isinstance(expected_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_hash)
            or not isinstance(run_id, str)
            or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}', run_id)
            or not executor.is_absolute() or not run_directory.is_absolute()):
        return dict(review, reason='Invalid full-cycle archive verifier inputs')

    # The portable entry point imports its adjacent package. -I would remove that
    # directory from sys.path. -E and -s exclude Python environment/user-site paths.
    command = [sys.executable, '-E', '-s', '-B', '-X', 'utf8', str(executor / 'run.py'),
               'qualify-run', '--edition', edition, '--run-directory', str(run_directory)]
    try:
        child = subprocess.run(command, cwd=executor, encoding='utf-8', stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=60, check=False)
    except subprocess.TimeoutExpired:
        return dict(review, reason='Archive verifier timed out')
    except OSError:
        return dict(review, reason='Archive verifier could not start')
    except UnicodeError:
        return dict(review, reason='Archive verifier response is not UTF-8')
    if child.returncode not in (0, 2):
        return dict(review, reason=f'Unexpected archive verifier exit code {child.returncode}')
    try:
        output = json.loads(child.stdout, object_pairs_hook=_unique_object)
    except (TypeError, ValueError, RecursionError):
        return dict(review, reason='Archive verifier did not return valid JSON')
    if (not isinstance(output, dict) or type(output.get('schemaVersion')) is not int
            or output['schemaVersion'] != 1 or output.get('edition') != edition):
        return dict(review, reason='Archive verifier response schema or edition does not match')
    checks = output.get('checks')
    if not _proof_checks(checks):
        return dict(review, reason='Archive verifier returned invalid proof checks')

    qualification = output.get('qualification')
    if (child.returncode == 2 and qualification == 'not-qualified' and 'runId' not in output
            and [(check['name'], check['status']) for check in checks] == [('archive', 'unverified')]):
        return dict(review, checks=checks, reason='Archive verifier could not identify the native run')
    if output.get('runId') != run_id:
        return dict(review, reason='Archive verifier run ID does not match')
    scenario_hash = output.get('scenarioSha256')
    if not isinstance(scenario_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', scenario_hash):
        return dict(review, reason='Archive verifier did not bind the executed scenario')
    if scenario_hash != expected_hash or not _matches_variant(output, variant):
        return dict(review, reason='Archive verifier scenario bytes or variant differ from the frozen plan')
    bound = dict(review, checks=checks, scenarioSha256=scenario_hash)
    if variant == TIMED_VARIANT:
        bound['variant'] = variant
    if child.returncode == 0 and verified(output, edition, run_id, expected_hash, variant=variant,
                                          prelaunch_vfs=bool(configuration.get('vfs_pins'))):
        return dict(bound, qualification='verified')
    if child.returncode == 2 and qualification == 'not-qualified' and any(check['status'] == 'unverified' for check in checks):
        return bound
    return dict(review, reason='Archive verifier exit status contradicts its proof checks')
