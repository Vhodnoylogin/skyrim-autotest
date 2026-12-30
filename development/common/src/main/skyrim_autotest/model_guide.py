"""Read the installed scenario interface without configuring a game session."""

from importlib.resources import files
import json

from . import __version__, component_selection
from .api_contract import devbench_requirement
from .scenarios import validate


CONTRACT = 'skyrim-autotest-guide/1'
SECTIONS = ('all', 'setup', 'platform', 'examples')


def resources_for(edition):
    for item in sorted(files('skyrim_autotest').joinpath('examples').iterdir(), key=lambda f: f.name):
        if not item.is_file() or not item.name.endswith('.json'):
            continue
        if item.name.startswith('test-extension-load-order.') or item.name.startswith('se-') == (edition == 'se'):
            yield item


def _examples(edition, only=None):
    examples = {}
    for entry in resources_for(edition):
        name = entry.name
        if only is not None and name != only:
            continue
        if name.endswith('.manifest.json'):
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


def _platform(edition):
    from .platform import ACTIONS, READS

    write_operations = sorted(name for name in ACTIONS if edition == 'vr' or name != 'controller.perform')
    platform = {'readOperations': sorted(READS), 'writeOperations': write_operations}
    platform['optionalVideo'] = {
        'requires': 'Host-pinned video_capture configuration, Windows and FFmpeg with gfxcapture by HWND',
        'tools': {'capture.video.start': {'name': 'take1'},
                  'capture.video.mark': {'label': 'First check', 'checkpointId': 'check01'},
                  'capture.video.stop': {}},
        'artifacts': ['recording.mp4', 'timeline.json'],
        'timing': 'Variable presentation timestamps for the window. Measure game frames separately.'}
    platform['worldSnapshot'] = {
        'name': 'Check the player model', 'tool': 'platform',
        'args': {'operation': 'world.read', 'request': {'observation': 'world.snapshot', 'refs': ['0x14']}},
        'assert': [{'path': 'refs.0.loaded3D', 'equals': True}],
    }
    if edition == 'vr':
        from .legacy_adapters import features
        platform['controllerActions'] = sorted(set(ACTIONS['controller.perform']).union(*features('CONTROLLER_ACTIONS')))
    else:
        from .se_gameplay import ACTIONS as gameplay_actions
        platform['seGameplayActions'] = sorted(gameplay_actions)
    return platform


def _setup(commands):
    return {
        'commands': commands,
        'modes': list(component_selection.MODES),
        'deferredModes': [],
        'assist': {'command': 'polygon', 'binding': ['provider', 'conversation', 'agent'],
                   'input': ['text', 'wav', 'push-to-talk'], 'defaultActions': ['inspect-scene'],
                   'speech': 'optional local Speech Broker v1', 'liveAudio': 'explicit device IDs only',
                   'guide': 'player-dialogue.md'},
        'agentSetup': {'manifest': 'dependencies.json',
                       'devbench': devbench_requirement(),
                       'api': {'transport': 'MCP stdio', 'entry': 'run.py api', 'localOnly': True},
                       'dashboard': {'optional': True, 'scope': 'one Launch Queue per Windows account',
                                     'singleton': True, 'viewerRequired': False,
                                     'detect': 'Read installation.launchQueue without contacting the queue.',
                                     'run': 'Automatic reservation if installed. Direct launch if absent. No double booking.'},
                       'speechRecipe': 'player-dialogue.md',
                       'speechRequired': False, 'speechSetup': 'only upon explicit request'},
    }


def catalogue(edition, components, commands, *, section='all'):
    """Build only the requested sections. The default preserves the full guide."""
    if section not in SECTIONS:
        raise ValueError('Unknown guide section')
    result = {'contract': CONTRACT, 'version': __version__, 'scope': 'installed-interface',
              'edition': edition, 'installedComponents': ['common', *components]}
    if section in ('all', 'setup'):
        result.update(_setup(commands))
    if section in ('all', 'platform'):
        result['platform'] = _platform(edition)
    if section in ('all', 'examples'):
        result['examples'] = [
            {'file': name, 'kind': scenario.get('kind', 'steps'),
             'stepCount': len(scenario.get('steps', ())) + len(scenario.get('postSteps', ()))}
            for name, scenario in _examples(edition).items()]
    return result
