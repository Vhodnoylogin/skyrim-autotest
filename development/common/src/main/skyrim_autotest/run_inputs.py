"""Bind executor intake to the files and configuration approved by the caller."""
import hashlib
import re

from .semantic_companion import canonical_hash as digest


VERSION = 1
FIELDS = ('configurationSha256', 'scenarioPlanSha256', 'scenarioBytesSha256', 'executorSourceSha256')
PROFILE_FIELD = 'qualificationProfileSha256'
PIN_FIELDS = (*FIELDS, PROFILE_FIELD)
_SHA256 = re.compile('[0-9a-f]{64}')


class InputMismatch(ValueError):
    def __init__(self, field, expected, observed):
        self.field, self.expected, self.observed = field, expected, observed
        super().__init__('Approved run input does not match executor intake: ' + field)


def validate(pins):
    if (type(pins) is not dict or type(pins.get('schemaVersion')) is not int or pins['schemaVersion'] != VERSION
            or not pins.keys() & set(PIN_FIELDS) or pins.keys() - {'schemaVersion', *PIN_FIELDS}
            or any(type(pins[key]) is not str or not _SHA256.fullmatch(pins[key])
                   for key in PIN_FIELDS if key in pins)):
        raise ValueError('Expected run input pins require schemaVersion 1 and at least one recognized SHA-256')
    return pins.copy()


def fingerprints(configuration, scenario, scenario_sha256, source_catalogue):
    return {'schemaVersion': VERSION, 'configurationSha256': digest(configuration),
            'scenarioPlanSha256': digest(scenario), 'scenarioBytesSha256': scenario_sha256,
            'executorSourceSha256': digest(source_catalogue)}


def require(expected, observed):
    for key in PIN_FIELDS:
        if key in expected and key in observed and expected[key] != observed[key]:
            raise InputMismatch(key, expected[key], observed[key])


def recorded(observed, expected):
    return {**observed, 'verifiedFields': [key for key in PIN_FIELDS if key in expected]}


def verify_record(state, result):
    proof = state.get('dispatchInputs')
    has_profile = 'qualificationProfileInputs' in state or 'qualificationProfileInputs' in result
    if proof is None and not has_profile and 'dispatchInputs' not in state and 'dispatchInputs' not in result:
        return None
    observed = fingerprints(state['configuration'], state['scenario'], state['scenarioHash'], state['executorHashes'])
    if has_profile or isinstance(proof, dict) and PROFILE_FIELD in proof:
        from .qualification_inputs import verify_profile_dispatch

        observed[PROFILE_FIELD] = verify_profile_dispatch(state, result)
    if type(proof) is not dict or set(proof) != {*observed, 'verifiedFields'}:
        raise ValueError('Run dispatch input proof is incomplete')
    fields = proof['verifiedFields']
    result_proof = result.get('dispatchInputs')
    if (type(fields) is not list or not fields or fields != [key for key in PIN_FIELDS if key in fields]
            or (PROFILE_FIELD in observed) != (PROFILE_FIELD in fields)
            or type(proof['schemaVersion']) is not int or proof != recorded(observed, fields)
            or type(result_proof) is not dict or type(result_proof.get('schemaVersion')) is not int
            or result_proof != proof):
        raise ValueError('Run dispatch input proof differs from the archived configuration, scenario or source')
    return proof


def scenario_bytes_sha256(raw):
    return hashlib.sha256(raw).hexdigest()
