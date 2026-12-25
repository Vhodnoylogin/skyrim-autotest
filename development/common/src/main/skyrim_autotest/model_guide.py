"""Read the installed scenario interface without configuring a game session."""

from importlib.resources import files
import json

from . import __version__, component_selection
from .scenarios import validate


CONTRACT = 'skyrim-autotest-guide/1'
_COMMON_EXAMPLE = 'test-extension-load-order.scenario.json'


def _examples(edition, only=None):
    resources = files('skyrim_autotest').joinpath('examples').iterdir()
    examples = {}
    for entry in sorted(resources, key=lambda resource: resource.name):
        name = entry.name
        if only is not None and name != only:
            continue
        if not entry.is_file() or not name.endswith('.json'):
            continue
        if name != _COMMON_EXAMPLE and name.startswith('se-') != (edition == 'se'):
            continue
        scenario = json.loads(entry.read_bytes())
        try:
            validate(scenario)
        except ValueError:
            # Some legacy templates require an external save pair before they are runnable.
            continue
        examples[name] = scenario
    return examples


def example(edition, name):
    scenario = _examples(edition, name).get(name)
    if scenario is None:
        raise ValueError('No source-valid bundled scenario with that name for ' + edition)
    return scenario


def catalogue(edition, components, commands):
    from .dashboard import DEFAULT_DB
    from .platform import ACTIONS, READS

    write_operations = sorted(name for name in ACTIONS if edition == 'vr' or name != 'controller.perform')
    platform = {'readOperations': sorted(READS), 'writeOperations': write_operations}
    if edition == 'vr':
        platform['controllerActions'] = sorted(ACTIONS['controller.perform'])
    else:
        from .se_gameplay import ACTIONS as gameplay_actions
        platform['seGameplayActions'] = sorted(gameplay_actions)
    return {
        'contract': CONTRACT,
        'version': __version__,
        'scope': 'installed-interface',
        'edition': edition,
        'installedComponents': ['common', *components],
        'commands': commands,
        'modes': list(component_selection.MODES),
        'deferredModes': ['assist'],
        'agentSetup': {'manifest': 'dependencies.json',
                       'dashboard': {'scope': 'single external installation for SE, VR and all profiles',
                                     'database': str(DEFAULT_DB.resolve()), 'singleton': True,
                                     'launcher': r'%LOCALAPPDATA%\Skyrim Launch Queue\Dashboard.cmd',
                                     'verify': 'Dashboard.cmd list --json', 'viewer': 'Dashboard.cmd watch',
                                     'viewerRequired': False,
                                     'run': 'Use --requester NAME. Never request a second ticket or pass --db.'},
                       'speechRecipe': 'assisted-voice-asr',
                       'speechRequired': False, 'speechSetup': 'only upon explicit request'},
        'platform': platform,
        'examples': [{'file': name, 'kind': scenario.get('kind', 'steps'),
                      'stepCount': len(scenario.get('steps', ())) + len(scenario.get('postSteps', ()))}
                     for name, scenario in _examples(edition).items()],
    }
