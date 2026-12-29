"""Recheck one distribution and the retained Polygon qualification for each edition."""

import argparse
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'common/src/main' if (ROOT / 'common/src/main').is_dir() else ROOT
sys.path[:0] = [str(ROOT / 'tools'), str(MAIN)]

from release_bundle import verify_bundle
from release_packet import read_packet
from skyrim_autotest import qualification_run, run_inputs
from skyrim_autotest.qualification_inputs import profile_input_sha256
from skyrim_autotest.scenarios import json_equal


_COMMON = {'executor-build', 'dispatch-inputs', 'run-lifecycle', 'owned-launch', 'prelaunch-vfs',
           'playable-world', 'loaded-modules', 'owned-and-original-saves', 'declared-gameplay',
           'native-timed-example', 'shutdown-and-restoration'}
_REQUIRED = {'se': _COMMON | {'inventory-movie-admission'}, 'vr': _COMMON | {'vr-physical-gameplay'}}
_REFUSALS = (KeyError, OSError, RuntimeError, TypeError, ValueError)
_ADDITIONAL_ACCEPTANCE = ('physical-vr-hardware', 'owner-handoff', 'live-text-and-voice',
                          'original-png', 'polygon-origin-delivery')


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _control_evidence(edition, state):
    """Project the input route and actions of the already verified canonical scenario."""
    driver, input_backend = state.get('driverBackend'), state.get('inputBackend')
    if edition == 'vr':
        _require((driver, input_backend) == ('file', 'driver'),
                 'VR timed qualification requires the original virtual OpenVR file driver')
        # DevBench observes the in-process OpenVR path even for virtual devices.
        route, devices = 'virtual-openvr-file', 'not-exercised'
        actions = ['controller-tracking', 'forward-movement', 'pickup-target-selection',
                   'pickup', 'higgs-grip', 'higgs-release']
        missing = ['inventory-menu', 'equip', 'weapon-draw', 'combat']
    else:
        _require((driver, input_backend) == ('none', 'devbench'),
                 'SE timed qualification requires the original DevBench input route')
        route, devices = 'devbench-keyboard-mouse', 'not-applicable'
        actions = ['forward-movement', 'aim', 'pickup', 'inventory-menu', 'equip', 'weapon-draw', 'combat']
        missing = []
    return {'route': route, 'inputBackend': input_backend, 'driverBackend': driver,
            'physicalVrDevices': devices, 'playerActions': actions, 'notExercised': missing,
            'sessionOperations': ['owned-save', 'owned-load']}


def verify_edition(edition, selection, bundle):
    path, sha256 = selection
    packet = read_packet(path, sha256)
    directory = packet['runDirectory']
    review = qualification_run.verify(directory, edition)
    result = {'edition': edition, 'status': 'unverified', 'runDirectory': str(directory),
              'packetSha256': packet['packetSha256']}
    if review['qualification'] != 'verified':
        result.update(reason='Native full-cycle archive did not verify',
                      refusedChecks=[row for row in review['checks'] if row['status'] != 'verified'])
        return result

    checks = {row['name']: row for row in review['checks']}
    _require(review['edition'] == edition and review['runId'] == directory.name
             and review.get('variant') == 'native-timed-example'
             and len(checks) == len(review['checks']) and checks.keys() == _REQUIRED[edition]
             and all(row['status'] == 'verified' for row in checks.values()),
             'Release requires the exact timed full-cycle variant and every proof for this edition')
    _require(json_equal(packet['recordedReview'], review),
             'Original Polygon verdict differs from independent replay of this archive')
    state = json.loads(qualification_run._bytes(directory / 'state.json'))
    _require(state.get('order', {}).get('id') == packet['attemptId'],
             'Archived run does not belong to the original Polygon qualification attempt')

    catalogue = bundle['executorSourceSha256']
    _require(checks['executor-build']['evidence']['catalogueSha256'] == catalogue,
             'Archived executor source differs from the pinned release distribution')
    pins = run_inputs.validate(packet['inputProof']['runInputPins'])
    _require(pins.keys() == {'schemaVersion', *run_inputs.PIN_FIELDS}
             and pins['executorSourceSha256'] == catalogue and pins['scenarioBytesSha256'] == review['scenarioSha256']
             and json_equal(checks['dispatch-inputs']['evidence'], run_inputs.recorded(pins, pins)),
             'Archived dispatch inputs differ from the original complete Polygon preflight pins')
    profile = packet['inputProof']['qualificationProfile']
    profile_order = state['profileOrderInputs']
    modules = checks['loaded-modules']['evidence']['modules']
    _require(profile['edition'] == edition and profile['profile'] == state['preflight']['profile']
             and pins[run_inputs.PROFILE_FIELD] == profile_input_sha256(profile)
             and Path(profile['sourcePath']) == Path(profile_order['sourceProfile'])
             and json_equal(profile['sourceHashes'], profile_order['files'])
             and json_equal(profile['moduleSha256'], modules),
             'Loaded modules or source profile order differ from the original Polygon preflight')
    timed = checks['native-timed-example']['evidence']['artifactPins']
    qualification_inputs = packet['inputProof']['qualificationInputs']
    _require(json_equal(timed, qualification_inputs['timedExample']),
             'Recorded timed provider or Papyrus script differs from Polygon preflight')
    if edition == 'vr':
        from skyrim_autotest import vr_driver
        from skyrim_autotest.runner import DRIVER_ZIP_HASH

        driver = vr_driver.qualification_proof(state, DRIVER_ZIP_HASH)
        bundled = 'bundledDriverSha256' in driver
        forbidden = 'stockDriverArchiveSha256' if bundled else 'bundledDriverSha256'
        for proof in (qualification_inputs, checks['owned-launch']['evidence']):
            _require(forbidden not in proof and all(proof.get(k) == v for k, v in driver.items()),
                     'Original VR bundled driver differs from preflight or the run' if bundled else
                     'Original VR stock driver archive differs from Polygon preflight or the run')
    controls = _control_evidence(edition, state)
    _require(read_packet(path, sha256) == packet, 'Polygon packet or run archive changed during replay')
    return {**result, 'status': 'verified', 'runId': review['runId'], 'scenarioSha256': review['scenarioSha256'],
            'packetId': packet['packetId'], 'attemptId': packet['attemptId'], 'archiveFiles': packet['runArchiveFiles'],
            'game': checks['run-lifecycle']['evidence']['game'], 'executorSourceSha256': catalogue,
            'sourceProfile': profile['profile'], 'loadedModuleSha256': modules, 'timedExample': timed,
            'verifiedChecks': sorted(checks), 'controlEvidence': controls}


def qualify(distribution, manifest_sha256, packets):
    result = {'schemaVersion': 1, 'scope': 'timed-full-cycle-release', 'readiness': 'not-qualified',
              'editions': {}, 'additionalAcceptanceRequired': list(_ADDITIONAL_ACCEPTANCE)}
    try:
        bundle = verify_bundle(distribution, manifest_sha256)
    except _REFUSALS as error:
        result['distribution'] = {'status': 'unverified', 'reason': str(error)}
        return result
    result['distribution'] = {'status': 'verified', **bundle}
    editions = result['editions']
    for edition in _REQUIRED:
        if edition not in packets:
            editions[edition] = {'edition': edition, 'status': 'missing', 'reason': 'Retained Polygon packet required'}
            continue
        try:
            editions[edition] = verify_edition(edition, packets[edition], bundle)
        except _REFUSALS as error:
            editions[edition] = {'edition': edition, 'status': 'unverified', 'reason': str(error)}
    if all(row['status'] == 'verified' for row in editions.values()):
        se, vr = editions['se'], editions['vr']
        if any(se[key] == vr[key] for key in ('packetSha256', 'packetId', 'attemptId', 'runId', 'game')):
            result['reason'] = 'SE and VR require independent Polygon attempts and game processes'
            return result
        try:
            _require(verify_bundle(distribution, manifest_sha256) == bundle,
                     'Distribution changed while verifying the two run archives')
        except _REFUSALS as error:
            result['distribution'] = {'status': 'unverified', 'reason': str(error)}
            return result
        result['readiness'] = 'qualified'
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', required=True, type=Path)
    parser.add_argument('--manifest-sha256', required=True)
    for edition in _REQUIRED:
        parser.add_argument(f'--{edition}-packet', type=Path)
        parser.add_argument(f'--{edition}-packet-sha256')
    args = parser.parse_args(argv)
    packets = {}
    for edition in _REQUIRED:
        path = getattr(args, f'{edition}_packet')
        sha256 = getattr(args, f'{edition}_packet_sha256')
        if (path is None) != (sha256 is None):
            parser.error(f'--{edition}-packet and --{edition}-packet-sha256 must be supplied together')
        if path is not None:
            packets[edition] = path, sha256
    result = qualify(args.distribution, args.manifest_sha256, packets)
    print(json.dumps(result, indent=2))
    return 0 if result['readiness'] == 'qualified' else 2


if __name__ == '__main__':
    raise SystemExit(main())
