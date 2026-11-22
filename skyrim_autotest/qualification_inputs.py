"""Verify inputs for the exact platform qualification before a session starts."""

from .editions import target
from .qualification_run import canonical_scenario


def plan(configuration, scenario, extension_plan):
    from .qualification_modules import declared_pins

    edition = target(configuration)['edition']
    if not canonical_scenario(edition, scenario):
        raise ValueError('Qualification input check requires the exact packaged full-cycle scenario')

    required = {'allow_owned_save_load': True}
    if edition == 'se':
        from .fixture_anchor import RECIPE, TRANSITION_RECIPE

        required.update(se_new_game_ui=True, se_shutdown='window-close-v1',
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
    proof = {'edition': edition, 'moduleSha256': declared_pins(configuration, edition, extension_plan)}
    if edition == 'se':
        from .inventory_movie import policy
        proof['inventoryMovieSha256'] = policy(configuration['inventory_movie'])['sha256']
    return proof


def check_files(configuration, proof):
    """Read operator inputs only. The selected profile and VFS still need preflight."""
    from . import runner

    receipt = {**proof, 'stagedSourcesVerified': runner.verify_staged_sources(configuration['staged_plugins'])}
    if proof['edition'] == 'vr':
        from . import vr_startup

        paths, runtime = vr_startup.registered_runtime(configuration['openvr_paths'])
        try:
            custody, _ = vr_startup.preflight(configuration['vr_process_custody'], runtime, paths)
        except (OSError, RuntimeError, ValueError) as error:
            raise ValueError('SteamVR preflight: ' + str(error)) from error
        driver = runner.verified_driver_build(configuration['runtime'])
        receipt.update(steamVrImages=len(custody['imageSha256']), fileAdapterSha256=driver['dllSha256'])
    return receipt
