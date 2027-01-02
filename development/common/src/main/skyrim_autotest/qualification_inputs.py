"""Verify inputs for the exact platform qualification before a session starts."""

import hashlib
from pathlib import Path

from .storage import sha
from .editions import target
from .qualification_run import canonical_scenario, standard_se_scenario
from .semantic_companion import canonical_hash as digest
from .semantic_companion import json_equal


def profile_input_sha256(proof):
    return digest({key: proof[key] for key in ('edition', 'profile', 'sourcePath', 'sourceHashes', 'moduleSha256')})


def profile_inputs_from_preflight(configuration, edition, extension_plan, preflight):
    from .qualification_modules import preflight_pins

    profile = preflight['profile']
    return {'edition': edition, 'profile': profile, 'sourcePath': str(Path(configuration['profiles']) / profile),
            'sourceHashes': preflight['profileHashes'],
            'moduleSha256': preflight_pins(configuration, edition, extension_plan, preflight)}


def verify_live_profile(state):
    """Recheck approved source order and required provider bytes before SKSE."""
    from . import profile_inputs

    approved = state['qualificationProfileInputs']
    configuration = state['configuration']
    if configuration.get('bridge_environment'):
        lease = state['environmentLease']
        if lease.get('state') != 'prepared' or lease.get('orderSha256') != approved['sourceHashes']:
            raise ValueError('Bridge did not confirm the requested qualification profile')
        dlls = state['preflight']['dlls']
    else:
        profile_inputs.pinned_order_documents(Path(approved['sourcePath']), approved['sourceHashes'])
        dlls = profile_inputs.installed_dlls(Path(configuration['mods']), configuration['required_mods'], fingerprint=sha)
    actual = profile_inputs_from_preflight(configuration, approved['edition'], state.get('testExtensionPlan', {}),
                                          {**state['preflight'], 'dlls': dlls})
    observed = profile_input_sha256(actual)
    from .run_inputs import PROFILE_FIELD, require

    require(state['dispatchInputs'], {PROFILE_FIELD: observed})
    return observed


def verify_profile_dispatch(state, result):
    """Reconstruct the preflight pin and bind its final pre-SKSE receipt."""
    from .run_inputs import PROFILE_FIELD

    expected = profile_inputs_from_preflight(state['configuration'], state['gameEdition'],
                                             state.get('testExtensionPlan', {}), state['preflight'])
    pin = profile_input_sha256(expected)
    source = state['profileOrderInputs']
    prepared = state['preparedInputsAtDispatch']
    copied = state.get('testProfile')
    if (not json_equal(state.get('qualificationProfileInputs'), expected)
            or not json_equal(result.get('qualificationProfileInputs'), expected)
            or source.get('sourceProfile') != expected['sourcePath']
            or not json_equal(source.get('files'), expected['sourceHashes'])
            or not isinstance(copied, str) or not copied or source.get('verifiedCopyBeforePreparation') != copied
            or not json_equal(result.get('profileOrderInputs'), source)
            or prepared.get(PROFILE_FIELD) != pin
            or not json_equal(result.get('preparedInputsAtDispatch'), prepared)):
        raise ValueError('Qualification profile input proof differs from source order or the pre-SKSE recheck')
    return pin


def plan(configuration, scenario, extension_plan):
    from .qualification_example import require_plan
    from .qualification_modules import declared_pins

    edition = target(configuration)['edition']
    if not canonical_scenario(edition, scenario):
        raise ValueError('Qualification input check requires the exact packaged full-cycle scenario')

    required = {'allow_owned_save_load': True}
    if edition == 'se':
        from .fixture_anchor import RECIPE, TRANSITION_RECIPE

        required.update(se_new_game_ui=True,
                        se_shutdown='main-menu-v1' if standard_se_scenario(scenario) else 'window-close-v1',
                        se_fixture_anchor=RECIPE, se_fixture_transition=TRANSITION_RECIPE)
    else:
        required['vr_shutdown'] = 'console-qqq-grace-v1'
    absent = [f'{key}={expected}' for key, expected in required.items()
              if type(configuration.get(key)) is not type(expected) or configuration[key] != expected]
    if edition == 'vr':
        absent.extend(key for key in ('vr_process_custody', 'vr_save_mapping') if not configuration.get(key))
    elif 'inventory_movie' not in configuration:
        absent.append('inventory_movie')
    if absent:
        raise ValueError('Full-cycle qualification requires: ' + ', '.join(absent))
    if configuration.get('interactive_session'):
        raise ValueError('Full-cycle qualification requires the automatic executor without an interactive_session')
    require_plan(scenario, extension_plan)
    proof = {'edition': edition, 'moduleSha256': declared_pins(configuration, edition, extension_plan)}
    from . import qualification_timing

    if qualification_timing.span(scenario) is not None:
        proof['timedExample'] = qualification_timing.require_plan(configuration, scenario, extension_plan)
    if edition == 'se':
        from .inventory_movie import policy
        proof['inventoryMovieSha256'] = policy(configuration['inventory_movie'])['sha256']
    return proof


def check_files(configuration, proof):
    """Read operator inputs only. The selected profile and VFS still need preflight."""
    from . import runner

    receipt = dict(proof)
    if configuration.get('bridge_environment'):
        receipt['stagedSources'] = 'pending-bridge-registration-check'
    else:
        receipt['stagedSourcesVerified'] = runner.verify_staged_sources(configuration['staged_plugins'])
    if proof['edition'] == 'vr':
        from . import vr_startup

        paths, runtime = vr_startup.registered_runtime(configuration['openvr_paths'])
        try:
            custody, _ = vr_startup.preflight(configuration['vr_process_custody'], runtime, paths)
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError('SteamVR preflight: ' + str(error)) from error
        receipt.update(steamVrImages=len(custody['imageSha256']),
                       **runner.qualification_driver_inputs(configuration['runtime']))
    return receipt


def check_profile(configuration, profile, extension_plan):
    """Inspect one named source profile and its planned disposable copy without MO2."""
    from . import copied_profile, profile_inputs
    from .qualification_modules import preflight_pins

    selected = target(configuration)
    edition = selected['edition']
    if configuration.get('bridge_environment'):
        from . import launch_vfs
        from .launch_target import profile_name
        from .bridge_environment import _hashes
        order = configuration.get('bridge_source_order')
        if not _hashes(order):
            raise ValueError('Offline qualification needs bridge_source_order from Bridge sourceOrder.orderSha256')
        approval = profile_inputs_from_preflight(configuration, edition, extension_plan, {
            'profile': profile_name(profile), 'profileHashes': order,
            'dlls': launch_vfs.module_pins(launch_vfs.configured_plan(configuration))})
        return dict(approval, scope='approved-inputs-only', launchChecked=False)
    source, loader = profile_inputs.launch_files(configuration, profile, selected)
    documents = profile_inputs.order_documents(source, require_all=True)
    _, required, effective = profile_inputs.selected_mods(configuration, documents['modlist.txt'])
    mods = Path(configuration['mods']).resolve()
    original = profile_inputs.qualification_locations(configuration, effective)
    selection = {'basis': 'ModOrganizer.ini', 'requestedProfile': profile, 'persistedProfile': original,
                 'status': 'matches-persisted-selection' if original == profile else 'persisted-selection-differs'}
    projection = None
    if 'copied_profile_mods' in configuration:
        projection = copied_profile.preview(documents, configuration['copied_profile_mods'])
    root, passive, original_openvr, _ = profile_inputs.root_builder_files(configuration, source, edition, require_idle=False)
    installed = profile_inputs.installed_dlls(mods, required, fingerprint=sha)
    pins = preflight_pins(configuration, edition, extension_plan, {'dlls': installed})
    root_builder = {'mode': 'copy' if root else 'passive' if passive else 'legacy-backup' if original_openvr else 'none',
                    'stockOpenVrSha256': sha(original_openvr) if original_openvr else None}
    if passive and 'officialContent' in passive:
        root_builder['officialContent'] = passive['officialContent']
    return {'scope': 'profile-files-only', 'profile': profile, 'edition': edition, 'sourcePath': str(source),
            'originalSelectedProfile': original, 'sourceProfileSelection': selection,
            'loader': loader, 'requiredMods': sorted(required),
            'enabledMods': sorted(effective), 'sourceHashes': {name: hashlib.sha256(raw).hexdigest()
                                                               for name, raw in documents.items()},
            'copiedProfile': projection, 'moduleSha256': pins, 'rootBuilder': root_builder}
