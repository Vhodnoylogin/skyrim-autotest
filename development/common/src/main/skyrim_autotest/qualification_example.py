"""Bind full-cycle gameplay evidence to the standalone native ABI example."""

import hashlib

from . import inspect_extension, test_extension
from .semantic_companion import canonical_hash as digest
from .restart_budget import step_identity
from .semantic_companion import json_equal
from .scenarios import VR_PROBE_KINDS


PROVIDER = 'autotest_example_player'
DLL = 'AutotestExampleObserver.dll'
VERSION = '1.0.0'
IDENTITY = {'extension': 'example.owned-snapshot', 'version': VERSION, 'operation': 'player', 'abiVersion': 1}
# The closed input descriptor in native/examples/OwnedSnapshotExample.cpp.
SCHEMA_SHA256 = '040e0272bf898d2f48ed0e17edfdc0cdc8c8b0f20d2c479432ab5d25326302ca'
_RESULT_TYPES = {'player.formId': 'string', 'player.loaded3D': 'boolean',
                 'player.position': 'number[]', 'units': 'string'}


def require_plan(scenario, plan):
    from .qualification_timing import span

    section = 'postSteps' if scenario.get('kind') in VR_PROBE_KINDS else 'steps'
    timed = span(scenario)
    boundary = timed[1] if timed is not None else len(scenario[section])
    expected = {f'{section}:{index}': step_identity(section, index, step)
                for index, step in enumerate(scenario[section][:boundary]) if step['tool'] == 'test-extension'}
    timed_slots = ({f'{section}:{index}' for index in range(boundary, timed[2] + 1)}
                   if timed is not None else set())
    if len(expected) != 2 or type(plan) is not dict or plan.keys() != expected.keys() | timed_slots:
        raise ValueError('Full-cycle qualification requires both prepared standalone ABI example steps')
    first = None
    for name, step in expected.items():
        record = plan[name]
        if type(record) is not dict:
            raise ValueError('Invalid prepared standalone ABI example step')
        export = record.get('export')
        manifest_hash = record.get('manifestSha256')
        if (set(record) != {*IDENTITY, 'step', 'export', 'request', 'manifestSha256'}
                or not json_equal({key: record[key] for key in IDENTITY}, IDENTITY)
                or not json_equal(record['step'], step) or not json_equal(record['request'], {})
                or type(manifest_hash) is not str or not test_extension.SHA256.fullmatch(manifest_hash)
                or type(export) is not dict):
            raise ValueError('Invalid prepared standalone ABI example step')
        inspect_extension.validate_export(export)
        if (export['kind'] != inspect_extension.KIND or export['provider'] != PROVIDER
                or export['providerVersion'] != VERSION or export['responseContract'] != 'owned-snapshot-v2'
                or export['providerModule']['basename'].casefold() != DLL.casefold()
                or digest(export['inputSchema']) != SCHEMA_SHA256 or export['inputs'] != []
                or not json_equal(export['resultTypes'], _RESULT_TYPES)):
            raise ValueError('Full-cycle qualification requires the exact standalone ABI example provider and schema')
        if first is None:
            first = record
        elif manifest_hash != first['manifestSha256'] or not json_equal(export, first['export']):
            raise ValueError('Standalone ABI example changes manifest or provider between samples')
    return first


def verify_manifest(record, raw, edition):
    if hashlib.sha256(raw).hexdigest() != record['manifestSha256']:
        raise ValueError('Standalone ABI example archived manifest differs from its pin')
    manifest = test_extension.parse_manifest(raw)
    if (manifest['abiVersion'] != IDENTITY['abiVersion'] or manifest['id'] != IDENTITY['extension']
            or manifest['version'] != VERSION or edition not in manifest['editions']
            or not json_equal(manifest['exports'].get('player'), record['export'])):
        raise ValueError('Standalone ABI example archived manifest does not match the prepared plan')


def verify_sample(slot, context, generation, previous):
    record, image, game = (context[key] for key in ('record', 'image', 'game'))
    export = record['export']
    proof = slot['proof']
    native = slot['native'][1][1]
    registry, capabilities, admission = slot.get('admission') or (None, None, None)
    if (registry is None or capabilities is None or admission is None
            or not registry[0] < capabilities[0] < admission[0] < proof['journal']['providerLine']):
        raise ValueError('Standalone ABI example lacks earlier native registry and capability admission')
    inspect_extension.require_registration(registry[1]['result'], PROVIDER, export['inputSchema'])
    reply = capabilities[1]['result']
    token, epoch = inspect_extension.require_capabilities(export, reply, game, [{}])
    admitted = {'module': image, 'session': token, 'epoch': epoch, 'inputSchemaSha256': SCHEMA_SHA256}
    if 'initialWorld' in reply:
        if context['edition'] != 'vr' or not json_equal(generation, context['generations'][0]):
            raise ValueError('Initial VR observation is outside the pre-load qualification world')
        admitted['initialWorld'] = inspect_extension.require_initial_vr_evidence(
            context['state'], export, game, generation, epoch, reply)
    expected_admission = {'game': game, 'worldGeneration': generation, 'bindings': {},
                          'observations': {PROVIDER: admitted}, 'planSha256': context['planSha256']}
    if context['endpointEvidence']:
        expected_admission['port'] = proof['journal']['port']
    actual_admission = {key: value for key, value in admission[1].items() if key not in ('at', 'kind', 'scenarioStep')}
    if timed_exports := context.get('timedExports'):
        from .qualification_modules import require_image

        providers = {item['provider']: item for item in timed_exports if item['kind'] == inspect_extension.KIND}
        binding_ids = {item['binding']['id'] for item in timed_exports if item['kind'] == 'native-binding'}
        pins = {pin['basename']: pin['sha256'] for item in timed_exports for pin in item.get('requiredModules', ())}
        observations, bindings = actual_admission['observations'], actual_admission['bindings']
        images = actual_admission.pop('requiredModuleImages', {})
        if (observations.keys() != {PROVIDER, *providers} or bindings.keys() != binding_ids
                or images.keys() != pins.keys()):
            raise ValueError('Timed qualification changed the declared extension admission participants')
        for name, sha256 in pins.items():
            require_image(name, sha256, images[name])
        for provider, declared in providers.items():
            pin = declared['providerModule']
            observed = observations[provider]
            require_image(pin['basename'].casefold(), pin['sha256'], observed['module'])
            if observed.get('inputSchemaSha256') != digest(declared['inputSchema']):
                raise ValueError('Timed qualification changed the declared observation schema')
        # The independent timed-effect verifier checks the timed admission and invocation in full.
        actual_admission.update(bindings={}, observations={PROVIDER: observations[PROVIDER]})
    if not json_equal(actual_admission, expected_admission):
        raise ValueError('Standalone ABI example admission differs from the proven module, process or world')
    raw = slot['raw']
    evidence = raw['evidence']
    nonce, wire = slot['extension']['nonce'], native['args']
    if (not json_equal(raw['extension'], IDENTITY) or evidence['manifestSha256'] != record['manifestSha256']
            or evidence.get('gameEdition') != context['edition'] or not json_equal(evidence.get('game'), game)
            or not json_equal(evidence.get('worldGeneration'), generation)
            or set(wire) != {'kind', 'action', 'timeoutMs', 'requestNonce'}
            or not inspect_extension._matches(export['inputSchema'], wire)):
        raise ValueError('Standalone ABI example sample differs from the pinned invocation or world')
    result = raw['result']
    cursor = inspect_extension.snapshot_cursor(export, record['request'], result, game, generation, admitted, nonce)
    inspect_extension.require_fresh_snapshot(previous, cursor)
    player = result['player']
    if (cursor['clockId'] != 'steady_clock' or cursor['epoch'] <= 0
            or player['formId'] != '0x00000014' or player['loaded3D'] is not True
            or len(player['position']) != 3 or result['units'] != 'skyrim_engine_units'
            or not json_equal(evidence.get('provider'),
                              {'identifier': PROVIDER, 'version': VERSION, 'module': image,
                               'inputSchemaSha256': SCHEMA_SHA256, 'sample': cursor})):
        raise ValueError('Standalone ABI example lacks an original typed player sample and matching cursor')
    proof['extension'] = {'manifestSha256': record['manifestSha256'], 'providerSha256': image['sha256'],
                          'worldGeneration': generation, 'epoch': cursor['epoch'], 'sequence': cursor['sequence'],
                          'registryLine': registry[0], 'capabilitiesLine': capabilities[0],
                          'admissionLine': admission[0]}
    if 'initialWorld' in admitted:
        proof['extension']['initialWorld'] = admitted['initialWorld']
    if context['endpointEvidence']:
        proof['extension']['port'] = expected_admission['port']
    return cursor
