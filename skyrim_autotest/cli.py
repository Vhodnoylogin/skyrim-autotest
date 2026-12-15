"""Single public entrypoint; stdlib-only and independent of project infrastructure."""
import argparse
import json
import os
from pathlib import Path
import sys
from . import __version__
from . import component_selection
from .config import P, ConfigurationError, load, template

PUBLIC_COMMANDS = ("init", "setup", "doctor", "guide", "prepare-vr", "config-check", "preflight", "run", "review-shutdown",
                   "status", "recover", "build-driver", "queue", "channel", "dashboard", "asr-bridge",
                   "owner-speech", "owner-text", "attach-interactive", "finish-interactive")
MAINTENANCE_COMMANDS = ("guardian", "review-plan", "validate-native14", "qualify-run",
                        "verify-motion", "verify-effect", "verify-snapshot-series", "verify-load",
                        "verify-photo", "verify-owner-capture", "compare-vfs", "review-draft")
_SEMI_TEST_COMMANDS = {
    'asr-bridge', 'channel', 'attach-interactive', 'finish-interactive', 'owner-text',
    'owner-speech', 'verify-owner-capture',
}
_VR_COMMANDS = {'prepare-vr', 'build-driver'}


def _guide_parser():
    parser = argparse.ArgumentParser(prog='skyrim-autotest guide',
                                     description='Print the model guide or export the installed scenario interface.')
    parser.add_argument('--json', action='store_true', help='Print the offline JSON guide')
    parser.add_argument('--edition', choices=component_selection.EDITIONS, help='Choose an installed edition')
    parser.add_argument('--example', help='Export a named bundled scenario as JSON')
    return parser


def _guide(argv, configuration):
    options = _guide_parser().parse_args(argv)
    if not options.json:
        if options.edition or options.example is not None:
            raise ConfigurationError('guide --edition and --example require --json')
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
        commands = [name for name in PUBLIC_COMMANDS
                    if ('semi-test' in components or name not in _SEMI_TEST_COMMANDS)
                    and (edition == 'vr' or name not in _VR_COMMANDS)]
        result = model_guide.catalogue(edition, components, commands)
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
    parser = argparse.ArgumentParser(prog="skyrim-autotest", add_help=False,
                                     epilog="Local commands: " + ", ".join(PUBLIC_COMMANDS))
    parser.add_argument("-h", "--help", action="store_true", help="Show command help")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", type=Path, help="External configuration JSON; required for live operations")
    parser.add_argument("command", nargs="?", metavar="COMMAND", choices=PUBLIC_COMMANDS + MAINTENANCE_COMMANDS)
    args, rest = parser.parse_known_args(argv)
    if args.command == 'dashboard':
        if args.config is not None:
            parser.error('Dashboard uses --db')
        from .dashboard import main as dashboard_main
        return dashboard_main([*rest, "--help"] if args.help else rest)
    if args.command == 'review-shutdown':
        if args.config is not None:
            parser.error('Shutdown review uses --run-directory')
        from .subject_shutdown import main as review_shutdown
        return review_shutdown([*rest, "--help"] if args.help else rest)
    if args.help:
        if args.command in ("run", "preflight"):
            from .runner import main as runner_main
            return runner_main([args.command, "--help"])
        if args.command == "prepare-vr":
            _vr_preparation_parser().print_help()
            return 0
        if args.command == "guide":
            _guide_parser().print_help()
            return 0
        parser.print_help()
        return 0
    if args.command is None:
        parser.error("a command is required")
    try:
        if args.command in _SEMI_TEST_COMMANDS:
            component_selection.require('semi-test')
        if args.command == 'asr-bridge':
            from .asr_bridge import main as bridge_main
            return bridge_main(rest)
        if args.command == 'owner-speech':
            from .owner_speech import main as owner_speech
            return owner_speech(rest, channel_config=args.config)
        if args.command == 'owner-text':
            from .owner_text import main as owner_text
            if args.config is not None:
                raise ConfigurationError('The attached run supplies its own exact channel configuration')
            return owner_text(rest)
        if args.command in ('setup', 'doctor'):
            from .setup import main as setup_main
            return setup_main(['install' if args.command == 'setup' else 'doctor', *rest])
        if args.command == 'channel':
            from .command_bus import main as channel_main
            if not args.config:
                raise ConfigurationError('Use --config <external command-channel JSON> for channel')
            return channel_main(['--config', str(args.config), *rest])
        if args.command == 'validate-native14':
            from .native14_cli import main as validate_native14
            return validate_native14(rest)
        if args.command == 'review-plan':
            from .test_plan import main as review
            return review(rest)
        if args.command == 'qualify-run':
            from .qualification_run import main as qualify_run
            return qualify_run(rest)
        if args.command == 'finish-interactive':
            from .interactive import finish_main
            return finish_main(rest)
        if args.command == 'attach-interactive':
            from .owner_attach import main as attach_main
            if args.config is not None:
                raise ConfigurationError('The attached run supplies its own exact channel configuration')
            return attach_main(rest)
        if args.command == 'verify-motion':
            from .motion_archive import main as verify_motion
            return verify_motion(rest)
        if args.command == 'verify-effect':
            from .effect_archive import main as verify_effect
            return verify_effect(rest)
        if args.command == 'verify-snapshot-series':
            from .snapshot_archive import main as verify_snapshot_series
            return verify_snapshot_series(rest)
        if args.command == 'verify-load':
            from .save_archive import main as verify_load
            return verify_load(rest)
        if args.command == 'verify-photo':
            from .photo_archive import main as verify_photo
            return verify_photo(rest)
        if args.command == 'verify-owner-capture':
            from .owner_capture_archive import main as verify_owner_capture
            return verify_owner_capture(rest)
        if args.command == 'review-draft':
            from .draft_readiness import main as review_draft
            return review_draft(rest)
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
            from importlib.resources import files
            examples = files("skyrim_autotest").joinpath("examples")
            for file in examples.iterdir():
                if not file.name.endswith(".json") or file.name.startswith('se-') != (options.edition == 'se'):
                    continue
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

            component_selection.require('vr')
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
        runner.configure(value)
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
            result = {"schemaVersion": 1, "configurationValid": True,
                      "runtime": str(P.runtime), "windows": os.name == "nt"}
            from .launch_vfs import configured_plan
            from .bridge_vfs import LEGACY_MAX_PATHS
            vfs_plan = configured_plan(value)
            if vfs_plan:
                result['vfsPlan'] = {'state': 'planned', 'files': vfs_plan}
                if len(vfs_plan) > LEGACY_MAX_PATHS:
                    result['vfsPlan']['minimumBridgePathLimit'] = len(vfs_plan)
            if options.scenario:
                scenario_bytes = options.scenario.read_bytes()
                scenario = json.loads(scenario_bytes.decode('utf-8-sig'))
                from .scenarios import validate
                from .editions import input_route, validate_initial_world, validate_scenario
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
                from .provider_plan import validate as validate_provider_plan
                validate_provider_plan(value, scenario, extensions)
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
            from .build_driver import main as build
            build()
            return 0
        if args.command == "queue":
            from .queue import main as queue
            return queue(rest)
        return runner.main([args.command, *rest])
    except (Exception, KeyboardInterrupt) as error:
        admission = getattr(error, 'admission', None)
        expected = (OSError, ValueError)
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
