"""Single public entrypoint; stdlib-only and independent of project infrastructure."""
import argparse
import json
import os
from pathlib import Path
import sys
from . import __version__
from . import component_selection
from .config import P, ConfigurationError, load, template

PUBLIC_COMMANDS = ("api", "vortex-inspect", "vortex-launch", "connect", "act", "polygon", "init", "setup", "doctor", "guide", "prepare-vr", "config-check", "preflight", "run", "review-shutdown",
                   "status", "recover", "build-driver", "queue", "channel", "dashboard", "asr-bridge",
                   "owner-speech", "owner-text", "attach-interactive", "finish-interactive",
                   "compatibility")
MAINTENANCE_COMMANDS = ("guardian", "review-plan", "validate-native14", "qualify-run",
                        "verify-motion", "verify-effect", "verify-snapshot-series", "verify-load",
                        "verify-photo", "verify-owner-capture", "compare-vfs", "review-draft")
_SEMI_TEST_COMMANDS = {
    'asr-bridge', 'channel', 'attach-interactive', 'owner-text',
    'owner-speech', 'verify-owner-capture',
}
_DIRECT = {
    'asr-bridge': 'asr_bridge',
    'act': 'agent_action',
    'polygon': 'polygon',
    'review-plan': 'test_plan',
    'qualify-run': 'qualification_run',
    'verify-motion': 'motion_archive',
    'verify-effect': 'effect_archive',
    'verify-snapshot-series': 'snapshot_archive',
    'verify-load': 'save_archive',
    'verify-photo': 'photo_archive',
    'verify-owner-capture': 'owner_capture_archive',
    'review-draft': 'draft_readiness',
    'owner-text': 'owner_text',
    'attach-interactive': 'owner_attach',
}
_VR_COMMANDS = {'prepare-vr', 'build-driver'}


def _commands(components, edition):
    return [name for name in PUBLIC_COMMANDS
            if ('semi-test' in components or name not in _SEMI_TEST_COMMANDS)
            and (name != 'dashboard' or Path(__file__).with_name('dashboard.py').is_file())
            and (edition == 'vr' or name not in _VR_COMMANDS)]


def _guide_parser():
    from .model_guide import SECTIONS
    parser = argparse.ArgumentParser(prog='skyrim-autotest guide',
                                     description='Print the model guide or export the installed scenario interface.')
    parser.add_argument('--json', action='store_true', help='Print the offline JSON guide')
    parser.add_argument('--edition', choices=component_selection.EDITIONS, help='Choose an installed edition')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--example', help='Export a named bundled scenario as JSON')
    selection.add_argument('--section', choices=SECTIONS, help='Read part of the JSON guide')
    parser.add_argument('--profile', help='Inspect a specific enabled MO2 profile')
    parser.add_argument('--mo2', type=Path, help='Portable MO2 directory for a separate mods folder')
    return parser


def _guide(argv, configuration):
    options = _guide_parser().parse_args(argv)
    inspect_profile = options.profile is not None or options.mo2 is not None
    section = options.section or 'all'
    if inspect_profile and (not options.json or options.example is not None or section not in ('all', 'setup')):
        raise ConfigurationError('Use --profile and --mo2 with guide --json for setup or the full guide, without --example')
    if not options.json:
        if options.edition or options.example is not None or options.section:
            raise ConfigurationError('guide --edition, --section and --example require --json')
        from importlib.resources import files
        print(files("skyrim_autotest").joinpath("AI_AGENTS.md").read_text(encoding="utf-8"))
        return 0
    if configuration is not None:
        raise ConfigurationError('The JSON guide does not use --config')
    from . import model_guide
    components = component_selection.selected() or component_selection.OPTIONAL
    edition = options.edition or ('vr' if 'vr' in components else 'se')
    if edition not in components:
        raise ConfigurationError('Missing installed Skyrim Autotest component: ' + edition)
    if options.example is None:
        result = model_guide.catalogue(edition, components, _commands(components, edition), section=section)
        from . import installation
        if section in ('all', 'setup') and (folder := installation.application()):
            from . import connection
            result['installation'] = connection.describe(edition, folder, options.mo2, options.profile)
        elif inspect_profile:
            raise ConfigurationError('Inspect profiles from the installed Autotest mod')
    else:
        result = model_guide.example(edition, options.example)
    print(json.dumps(result, indent=2))
    return 0


def _vr_preparation_parser():
    parser = argparse.ArgumentParser(prog="skyrim-autotest prepare-vr",
                                     description="Print a VR configuration fragment for the registered SteamVR installation.")
    parser.add_argument("--openvr-paths", type=Path, default=Path(template("vr")["openvr_paths"]),
                        help="OpenVR paths file used by the target VR configuration (defaults to the Windows user registration)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--exact", action="store_true", help="Pin this installation for exact replay")
    mode.add_argument("--review-from", type=Path,
                      help="Review replacements for the custody pins in this existing VR configuration")
    parser.add_argument("--expected-build", metavar="ID",
                        help="SteamVR build ID to review with --review-from")
    return parser


def main(argv=None):
    parser = argparse.ArgumentParser(prog="skyrim-autotest", add_help=False)
    parser.add_argument("-h", "--help", action="store_true", help="Show command help")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, help="External configuration JSON; required for live operations")
    parser.add_argument("command", nargs="?", metavar="COMMAND", choices=PUBLIC_COMMANDS + MAINTENANCE_COMMANDS)
    args, rest = parser.parse_known_args(argv)
    if args.command == 'vortex-launch':
        from .vortex_launch import main as launch_vortex
        return launch_vortex(['--help'] if args.help else rest)
    if args.command == 'vortex-inspect':
        if args.config is not None:
            parser.error('Vortex inspection takes a deployment inventory')
        from .vortex_inspect import main as inspect_vortex
        return inspect_vortex(['--help'] if args.help else rest)
    if args.command == 'dashboard':
        if args.config is not None:
            parser.error('Dashboard uses --db')
        if not Path(__file__).with_name('dashboard.py').is_file():
            parser.error('Use the separate Launch Queue download for the viewer and external reservations')
        from .dashboard import main as dashboard_main
        return dashboard_main([*rest, "--help"] if args.help else rest)
    if args.command == 'review-shutdown':
        if args.config is not None:
            parser.error('Shutdown review uses --run-directory')
        from .subject_shutdown import main as review_shutdown
        return review_shutdown([*rest, "--help"] if args.help else rest)
    if args.help:
        if args.command == 'api':
            from .agent_api import parser as api_parser
            api_parser().print_help()
            return 0
        if args.command in ("run", "preflight"):
            from .runner import main as runner_main
            return runner_main([args.command, "--help"])
        if args.command == "prepare-vr":
            _vr_preparation_parser().print_help()
            return 0
        if args.command == "guide":
            _guide_parser().print_help()
            return 0
        if args.command == 'connect':
            from .connection import main as connect
            return connect(['--help'])
        if args.command == 'compatibility':
            from .research import main as compatibility_main
            return compatibility_main(['--help'], args.config)
        if args.command in ('act', 'polygon'):
            from importlib import import_module
            return import_module('.' + _DIRECT[args.command], __package__).main([*rest, '--help'])
        components = component_selection.selected() or component_selection.OPTIONAL
        parser.epilog = "Local commands: " + ", ".join(_commands(components, 'vr' if 'vr' in components else 'se'))
        parser.print_help()
        return 0
    if args.command is None:
        parser.error("a command is required")
    try:
        if args.command == 'api':
            from .agent_api import main as serve_api
            return serve_api(rest, args.config)
        if args.command == 'connect':
            from .connection import main as connect
            return connect(rest, args.config)
        if args.command == 'compatibility':
            from .research import main as compatibility_main
            return compatibility_main(rest, args.config)
        if args.command in _SEMI_TEST_COMMANDS:
            component_selection.require('semi-test')
        if args.command == 'validate-native14':
            from .legacy_adapters import tool
            return tool('native14').validate_cli(rest)
        if args.command in _VR_COMMANDS:
            component_selection.require('vr')
        if args.command in ('verify-motion', 'verify-photo'):
            component_selection.require('se')
        if args.command in _DIRECT:
            from importlib import import_module
            if args.config is not None and args.command in ('act', 'polygon', 'owner-text', 'attach-interactive'):
                raise ConfigurationError('The attached run supplies its own exact channel configuration')
            try:
                command = import_module('.' + _DIRECT[args.command], __package__)
            except ModuleNotFoundError as error:
                if error.name != __package__ + '.' + _DIRECT[args.command]:
                    raise
                raise ConfigurationError(f'{args.command} requires the full portable developer kit') from error
            return command.main(rest)
        if args.command == 'owner-speech':
            from .owner_speech import main as owner_speech
            return owner_speech(rest, channel_config=args.config)
        if args.command in ('setup', 'doctor'):
            from .setup import main as setup_main
            return setup_main(['install' if args.command == 'setup' else 'doctor', *rest])
        if args.command == 'channel':
            from .command_bus import main as channel_main
            if not args.config:
                raise ConfigurationError('Use --config <external command-channel JSON> for channel')
            return channel_main(['--config', str(args.config), *rest])
        if args.command == 'finish-interactive':
            from .interactive import finish_main
            return finish_main(rest)
        if args.command == 'compare-vfs':
            from .vfs_compare import compare
            sub = argparse.ArgumentParser(prog='skyrim-autotest compare-vfs')
            sub.add_argument('--left', type=Path, required=True)
            sub.add_argument('--right', type=Path, required=True)
            sub.add_argument('--left-restart', type=int, default=0)
            sub.add_argument('--right-restart', type=int, default=0)
            options = sub.parse_args(rest)
            comparison = compare(options.left, options.right, left_restart_ordinal=options.left_restart,
                                 right_restart_ordinal=options.right_restart)
            print(json.dumps(comparison, indent=2))
            return 0 if comparison['status'] == 'verified' else 2
        if args.command == "guide":
            return _guide(rest, args.config)
        if args.command == "init":
            sub = argparse.ArgumentParser(prog="skyrim-autotest init")
            sub.add_argument("--directory", type=Path)
            sub.add_argument("--bridge-port", type=int, help="MO2 API Bridge port for the new template (1-65535)")
            sub.add_argument("--spec", type=Path, help='Deploy filled external configuration from a pinned setup specification')
            sub.add_argument("--edition", choices=['vr', 'se'])
            options = sub.parse_args(rest)
            if options.spec:
                if options.bridge_port is not None:
                    raise ConfigurationError('Set bridge_port in the setup specification instead')
                if options.directory:
                    raise ConfigurationError('Choose either --spec or the legacy --directory template')
                from .setup import main as setup_main
                return setup_main(['install', '--spec', str(options.spec)])
            if not options.directory:
                raise ConfigurationError('init requires --spec or --directory')
            options.edition = options.edition or component_selection.default_edition()
            component_selection.require(options.edition)
            settings = template(options.edition)
            if options.bridge_port is not None:
                if not 1 <= options.bridge_port <= 65535:
                    raise ConfigurationError('--bridge-port must be in [1, 65535]')
                settings['bridge_port'] = options.bridge_port
            directory = options.directory.resolve()
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "config.json").open("x", encoding="utf-8") as stream:
                json.dump(settings, stream, indent=2)
            from .model_guide import resources_for
            for file in resources_for(options.edition):
                with (directory / file.name).open("xb") as stream:
                    stream.write(file.read_bytes())
            instruction = "Replace the local paths and confirm the MO2 API Bridge port. Supply a hash-pinned save fixture when the scenario requires one."
            if options.edition == 'vr':
                instruction += " Generate the SteamVR configuration fragment with prepare-vr."
            print(json.dumps({"configuration": str(directory / "config.json"), "instruction": instruction}))
            return 0
        from . import runner, native
        if args.command == "prepare-vr":
            from .vr_startup import prepare_process_custody
            if args.config is not None:
                raise ConfigurationError('Use prepare-vr --openvr-paths PATH to select the OpenVR registration')
            options = _vr_preparation_parser().parse_args(rest)
            if (options.review_from is None) != (options.expected_build is None):
                raise ConfigurationError('--review-from and --expected-build must be supplied together')
            if options.review_from is None:
                result = {'vr_process_custody': prepare_process_custody(options.openvr_paths, exact=options.exact)}
            else:
                from .vr_pin_review import review

                if os.name != 'nt':
                    raise ConfigurationError('SteamVR signature review requires Windows')
                result = review(options.review_from, options.openvr_paths, options.expected_build)
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "guardian":
            if len(rest) not in (1, 2):
                raise ConfigurationError("Guardian needs a run directory and optional startup nonce")
            directory = Path(rest[0]).resolve()
            state = runner.read_json(directory / "state.json")
            runner.configure(state["configuration"])
            runner.guardian(directory, rest[1] if len(rest) == 2 else None)
            return 0
        if not args.config:
            raise ConfigurationError("Use --config <external JSON> for " + args.command)
        value = load(args.config)
        runner.bind_runtime()
        if args.command == "config-check":
            options_parser = argparse.ArgumentParser(prog='skyrim-autotest config-check')
            options_parser.add_argument('--scenario', type=Path)
            options_parser.add_argument('--qualification', action='store_true')
            options_parser.add_argument('--profile')
            options = options_parser.parse_args(rest)
            if options.profile is not None and not options.qualification:
                raise ConfigurationError('config-check --profile requires --qualification')
            if options.qualification and options.scenario is None:
                raise ConfigurationError('config-check --qualification requires --scenario PATH')
            from .api_contract import devbench_requirement
            result = {"schemaVersion": 1, "configurationValid": True,
                      "devbenchRequirement": devbench_requirement(),
                      "runtime": str(P.runtime), "windows": os.name == "nt"}
            from . import queue_client
            result['launchQueue'] = queue_client.describe(value.get('mo2'))
            from .editions import input_route
            if input_route(value)[0] == 'file':
                result['vrFileDriver'] = runner.file_driver_status(P.runtime)
            from .launch_vfs import configured_plan
            from .bridge_vfs import LEGACY_MAX_PATHS
            if options.scenario:
                from . import provider_plan
                scenario_bytes = options.scenario.read_bytes()
                scenario = json.loads(scenario_bytes.decode('utf-8-sig'))
                value = provider_plan.prepare(value, scenario)
            vfs_plan = configured_plan(value)
            if vfs_plan:
                result['vfsPlan'] = {'state': 'planned', 'files': vfs_plan}
                if len(vfs_plan) > LEGACY_MAX_PATHS:
                    result['vfsPlan']['minimumBridgePathLimit'] = len(vfs_plan)
            if options.scenario:
                from .scenarios import validate
                from .editions import validate_initial_world, validate_scenario
                from .restart_budget import plan
                from .test_extension import describe_plan, prepare as prepare_extensions
                validate(scenario, value)
                driver, control = input_route(value)
                se_fixture_budget = validate_scenario(value, scenario, driver, control)
                if driver == 'hardware':
                    from .vr_hardware import configured_route
                    result['vrHardware'] = configured_route(value, value['openvr_paths'])
                validate_initial_world(scenario)
                result.update(scenarioValid=True, reservedRestarts=plan(scenario)['maximum'])
                if se_fixture_budget is not None:
                    result['seFixtureBudget'] = se_fixture_budget
                extensions, _ = prepare_extensions(value, scenario)
                provider_plan.validate(value, scenario, extensions)
                from . import executor_sources, run_inputs
                package = Path(runner.__file__).parent
                sources = executor_sources.catalogue(executor_sources.read(package))
                executor_sources.require_compiled(package, sources)
                result['runInputPins'] = run_inputs.fingerprints(
                    value, scenario, run_inputs.scenario_bytes_sha256(scenario_bytes), sources)
                if extensions:
                    result['extensionSteps'] = len(extensions)
                    result['testExtensionPlan'] = describe_plan(extensions)
                if options.qualification:
                    from .qualification_inputs import check_files, check_profile, plan as qualification_plan, profile_input_sha256
                    result['qualificationInputs'] = check_files(value, qualification_plan(value, scenario, extensions))
                    if options.profile is not None:
                        profile = check_profile(value, options.profile, extensions)
                        result['qualificationProfile'] = profile
                        result['runInputPins'][run_inputs.PROFILE_FIELD] = profile_input_sha256(profile)
            # Tokens are paths only; their contents are never read or returned here.
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "status":
            return runner.main(["status", *rest])
        if os.name != "nt":
            raise ConfigurationError("Live testing and recovery require Windows")
        if args.command == "build-driver":
            if value.get('game_edition') == 'se':
                raise ConfigurationError('Skyrim SE does not use the VR driver')
            if rest:
                raise ConfigurationError("Unexpected arguments to build-driver")
            from . import vr_driver
            if vr_driver.bundled():
                status = runner.file_driver_status(P.runtime)
                if not status['ready']:
                    raise ConfigurationError(status['reason'])
                print(json.dumps(dict(status, buildPerformed=False)))
                return 0
            from .build_driver import main as build
            build()
            return 0
        if args.command == "queue":
            from .queue import main as queue
            return queue(rest)
        return runner.main([args.command, *rest])
    except (Exception, KeyboardInterrupt) as error:
        admission = getattr(error, 'admission', None)
        import sqlite3
        expected = (OSError, ValueError, sqlite3.Error)
        if 'runner' in locals():
            expected += (runner.Blocked, native.Busy)
        if admission is None and not isinstance(error, expected):
            raise
        result = {'result': 'blocked', 'reason': admission['failure']['reason'] if admission else str(error)}
        if admission is not None:
            result['admission'] = admission
        if isinstance(error, ConfigurationError) and error.diagnostic is not None:
            result['configurationError'] = error.diagnostic
        print(json.dumps(result))
        return 130 if isinstance(error, KeyboardInterrupt) else 2
