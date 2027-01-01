"""Build, verify and assemble selectable resources over one exact release executor."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'common/src/main'), str(ROOT)]

from skyrim_autotest import __version__, component_selection
from skyrim_autotest.command_bus import external_path
from skyrim_autotest.semantic_companion import canonical_hash as digest
from tools import release_bundle as canonical
from tools.build_distribution import write_archive


MANIFEST = 'components.json'
CONTRACT = 'skyrim-autotest-components/1'
COMMON = 'common'
PARTS = (COMMON, *component_selection.OPTIONAL)
# Every executor input gets an explicit owner. New runtime code must not silently ship in both editions.
_MODULES = {
    'common': '''
        __init__ __main__ actor_domain actor_inspection actor_scene admission_receipts agent_action
        agent_api agent_tools api_contract bootstrap boundary_collection bridge_environment bridge_readiness bridge_run bridge_save_receipts bridge_status bridge_vfs
        capture_artifact capture_events cli
        collected_fault collection command_bus command_bus_http command_bus_mcp command_endpoint
        component_selection config connection copied_profile crash_capture process_names queue_client devbench_startup
        startup_diagnostics startup_wait
        editions effect_archive effect_witness executor_sources exit_projection
        fixture_actors fixture_anchor fixture_files fixture_request fixture_visibility
        frame_progress game_restart game_shutdown game_wait guardian_startup initial_world input_activity world_events world_state
        inspect_dependencies inspect_extension inspect_series installation launch_target installed_plugins interactive
        interactive_artifacts interactive_bindings inventory_events launch_attempts launch_lineage
        launch_receipts launch_recovery launch_refusal launch_vfs legacy_adapters managed_profile_archive
        local_endpoint manual_timeout mapped_image_win32 mapped_images menu_shutdown minidump mo2_downloads mo2_profile mo2_shutdown
        modal_debug model_guide native native_session npc_persistence numeric observer_query owned_saves owner_return owner_scene
        pex pex_format research
        photo_index photography photography_pose photography_region platform platform_client platform_math
        player_equipment plugin_forms plugin_order process_exit producer_timing profile_cache profile_inputs
        provider_plan qualification_devbench qualification_example qualification_inputs
        qualification_modules qualification_run qualification_saves qualification_steps qualification_timing
        queue queue_manager queue_handoff read_batch readiness_reads readiness_state reference_state
        restart_budget rollback root_builder run_inputs run_outcomes run_review runner runner_monitor runtime_items
        save_custody save_mapping save_protection scenario_evidence scenarios
        semantic_companion session_guard setup skse_logs skse_log_win32 startup_ui startup_world steam_restore steamvr_profile
        storage subject_reads subject_shutdown test_extension test_plan transport vfs_compare video visual_freeze
        dialogue owner_attach owner_reply_artifact owner_text polygon speech_broker windows_fault
    '''.split(),
    'se': '''
        engine_hit_witness fixture_confirmation inventory_actions inventory_movie load_modal menu_crosshair
        menu_pick_comparison qualification_inventory
        qualification_se_look qualification_se_motion root_builder_passive se_camera se_combat_lane
        se_fixture_plan se_fixture_retirement se_gameplay se_look se_motion se_official_profile se_wait
        se_photography se_standard_shutdown se_startup skyui_navigation
    '''.split(),
    'vr': '''
        build_driver grip_exchange hardware mobility_probe qualification_vr qualification_vr_continuation
        raw_openvr reach_posture virtual_calibration vr_button vr_control vr_controller vr_driver
        vr_grip_continuation vr_grip_fixture vr_grip_observation vr_hand_motion vr_hand_world
        vr_handler_debug vr_hardware vr_hardware_pickup vr_inventory vr_melee vr_motion vr_pickup
        vr_pickup_binding vr_pin_review vr_probe vr_process_custody vr_save_mapping vr_session vr_startup
        vr_startup_evidence vr_startup_stacks vr_tween vr_weapon
    '''.split(),
    'semi-test': '''
        asr_bridge assisted_capture microphone_probe owner_capture_archive
        owner_speech voice_audio voice_inbox voice_listener voice_operator
    '''.split(),
}
# Standalone reviews and shared adapter utilities belong to the portable kit.
_DEVELOPER = {
    'common': 'adapter_contract dashboard dashboard_reset draft_readiness fixture_settings platform_mapping readback_archive restart_archive save_archive snapshot_archive',
    'se': 'motion_archive photo_archive photo_selection',
    'vr': 'tracking_basis',
}
_DEVELOPER_FILES = {f'skyrim_autotest/{name}.py': role
                    for role, names in _DEVELOPER.items() for name in names.split()}
_MODULES['developer'] = [name for names in _DEVELOPER.values() for name in names.split()]
_RUNTIME = {
    f'skyrim_autotest/{name}.py': role for role, modules in _MODULES.items() for name in modules
}
if len(_RUNTIME) != sum(map(len, _MODULES.values())):
    raise ValueError('Executor module assigned to more than one role')
_RUNTIME.update({'skyrim_autotest/' + name: 'vr'
                 for name in ('autotest_protocol.h', 'driver_protocol_v2.h', 'driver_sources.json')})


def runtime_files(*roles):
    return {name for name, role in _RUNTIME.items() if role in roles}


_FILES = {
    'se': ('skyrim_autotest/examples/se-', 'docs/se-', 'docs/devbench-136-engine-hit.md',
           'docs/devbench-136-inventory-menu.md', 'docs/devbench-136-se-combined.md',
           'docs/devbench-modern-se.md', 'docs/photography-se.md', 'native/devbench/SEGameplayLook.h', 'native/wait/',
           'tests/native/se_wait_scope.cpp', 'tools/native/build_se_wait.py',
           'tools/apply_devbench_136_se_combined.py', 'tools/devbench_136_se_look.py'),
    'vr': ('skyrim_autotest/examples/vr-', 'skyrim_autotest/examples/startup.json', 'docs/vr-', 'docs/driver-protocol.md', 'docs/root-builder.md',
           'native/devbench/VRDeviceProvenance.inl',
           'native/vr-capture/', 'tests/native/vr_png_', 'tools/native/vr_original_capture.',
           'native/vr-inventory/', 'tests/native/InventorySelectionTest.cpp', 'tools/native/vr_inventory_selection.',
           'tools/apply_devbench_139_vr_provenance.py', 'tools/recover_vr_reboot.py',
           'tests/test_vr_boot_recovery.py'),
    'semi-test': ('docs/interactive-agent.md', 'docs/assisted-voice.md', 'docs/voice-operator.md',
                  'docs/voice-v2.md',
                  'integrations/codex-voice-bridge.js', 'skyrim_autotest/resources/semi-test.config-fragment.json'),
}


def _role(name):
    if name in _RUNTIME:
        # Tools for the full developer installation never enter the public allowlist.
        return _DEVELOPER_FILES.get(name, _RUNTIME[name])
    path = PurePosixPath(name)
    if path.parent == canonical._PACKAGE and path.suffix in canonical._CATALOGUE_SUFFIXES:
        raise ValueError('Unassigned executor input: ' + name)
    return next((role for role, paths in _FILES.items() if name.startswith(paths)), COMMON)


def _requires(role):
    return {'requiresAll': [] if role == COMMON else [COMMON],
            'requiresOneOf': list(component_selection.EDITIONS) if role == 'semi-test' else []}


def _archive_name(role):
    return f'skyrim-autotest-{__version__}-{role}.zip'


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _encode(record):
    return (json.dumps(record, indent=2, sort_keys=True) + '\n').encode('utf-8')


def _fresh(path):
    path = external_path(Path(path).absolute(), 'component output')
    if path.exists():
        raise ValueError('Component output must be a fresh directory')
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _catalogue(files):
    return {path.name: pin for name, pin in files.items()
            if (path := PurePosixPath(name)).parent == canonical._PACKAGE
            and path.suffix in canonical._CATALOGUE_SUFFIXES}


def _manifest(directory, manifest_sha256):
    path = directory / MANIFEST
    if (not canonical._is_hash(manifest_sha256)
            or not 0 < canonical._regular(path).st_size <= canonical._MAX_MANIFEST):
        raise ValueError('A bounded component manifest and its exact SHA-256 are required')
    with path.open('rb') as stream:
        raw = stream.read(canonical._MAX_MANIFEST + 1)
    if len(raw) > canonical._MAX_MANIFEST or _hash(raw) != manifest_sha256:
        raise ValueError('Component manifest differs from its pinned SHA-256')
    manifest = json.loads(raw, object_pairs_hook=canonical._object)
    if (type(manifest) is not dict or set(manifest) != {'contract', 'version', 'canonicalManifestSha256',
            'canonicalSourceFilesSha256', 'executorSourceSha256', 'components'}
            or manifest['contract'] != CONTRACT or manifest['version'] != __version__
            or any(not canonical._is_hash(manifest[key]) for key in
                   ('canonicalManifestSha256', 'canonicalSourceFilesSha256', 'executorSourceSha256'))
            or type(manifest['components']) is not dict or set(manifest['components']) != set(PARTS)):
        raise ValueError('Unsupported Skyrim Autotest component manifest')
    all_files = {}
    for role, part in manifest['components'].items():
        if (type(part) is not dict or set(part) != {'requiresAll', 'requiresOneOf', 'artifact', 'files'}
                or any(part[key] != value for key, value in _requires(role).items())):
            raise ValueError('Invalid dependency declaration for component ' + role)
        pin, files = part['artifact'], part['files']
        if (type(pin) is not dict or set(pin) != {'name', 'sha256', 'size'}
                or pin['name'] != _archive_name(role) or not canonical._is_hash(pin['sha256'])
                or type(pin['size']) is not int or not 0 < pin['size'] <= canonical._MAX_ARTIFACT
                or type(files) is not dict or not 0 < len(files) <= canonical._MAX_FILES):
            raise ValueError('Invalid release inventory for component ' + role)
        if any(not canonical._safe_name(name) or not canonical._source_name(name)
               or _role(name) != role or not canonical._is_hash(sha) for name, sha in files.items()):
            raise ValueError('File is outside its declared component: ' + role)
        all_files.update(files)
    names = {name.casefold() for name in all_files}
    if (len(names) != len(all_files) or len(names) > canonical._MAX_FILES
            or any(str(parent).casefold() in names for name in all_files for parent in PurePosixPath(name).parents)
            or component_selection.FILENAME.casefold() in names
            or 'run.py' not in all_files or not _RUNTIME.keys() <= all_files.keys()
            or manifest['canonicalSourceFilesSha256'] != digest(all_files)
            or manifest['executorSourceSha256'] != digest(_catalogue(all_files))):
        raise ValueError('Component inventory differs from the common executor and canonical projection')
    return manifest


def _archive_inventory(directory, role, part):
    pin = part['artifact']
    actual, _ = canonical._archive(directory / pin['name'], pin)
    if actual != part['files']:
        raise ValueError('Component archive contents differ from the manifest: ' + role)


def verify(directory, manifest_sha256):
    directory = Path(directory).absolute()
    canonical._regular(directory, directory=True)
    manifest = _manifest(directory, manifest_sha256)
    for role, part in manifest['components'].items():
        _archive_inventory(directory, role, part)
    return manifest


def build(distribution, manifest_sha256, output):
    distribution = Path(distribution).absolute()
    bundle = canonical.verify_bundle(distribution, manifest_sha256)
    source = canonical._manifest(distribution / 'manifest.json', manifest_sha256)
    portable = canonical._artifact_rows(bundle['artifacts'])['portable']['name']
    output = _fresh(output)
    artifacts = {}
    with tempfile.TemporaryDirectory(prefix='autotest-components-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'release'
        staged.mkdir()
        with ZipFile(distribution / portable) as archive:
            groups = {role: {} for role in PARTS}
            for name, pin in source['sourceFiles'].items():
                raw = archive.read(name)
                if _hash(raw) != pin:
                    raise ValueError('Canonical source changed during component projection')
                groups[_role(name)][name] = raw
        for role, entries in groups.items():
            output_zip = staged / _archive_name(role)
            write_archive(output_zip, entries)
            artifacts[role] = {**_requires(role), 'files': {name: source['sourceFiles'][name] for name in entries},
                               'artifact': {'name': output_zip.name, 'size': output_zip.stat().st_size,
                                            'sha256': _hash(output_zip.read_bytes())}}
        manifest = {'contract': CONTRACT, 'version': __version__, 'canonicalManifestSha256': manifest_sha256,
                    'canonicalSourceFilesSha256': digest(source['sourceFiles']),
                    'executorSourceSha256': bundle['executorSourceSha256'], 'components': artifacts}
        data = _encode(manifest)
        (staged / MANIFEST).write_bytes(data)
        verify(staged, _hash(data))
        staged.rename(output)
    return manifest


def install(directory, manifest_sha256, output, selected):
    selected = component_selection.roles(selected)
    directory = Path(directory).absolute()
    canonical._regular(directory, directory=True)
    manifest = _manifest(directory, manifest_sha256)
    output = _fresh(output)
    parts = manifest['components']
    present = (COMMON, *selected)
    for role in present:
        _archive_inventory(directory, role, parts[role])
    with tempfile.TemporaryDirectory(prefix='autotest-install-', dir=output.parent) as temporary:
        staged = Path(temporary) / 'executor'
        staged.mkdir()
        for role in present:
            part = parts[role]
            with ZipFile(directory / part['artifact']['name']) as archive:
                for name, pin in part['files'].items():
                    raw = archive.read(name)
                    if _hash(raw) != pin:
                        raise ValueError('Component changed during installation: ' + role)
                    path = staged / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open('xb') as stream:
                        stream.write(raw)
        (staged / component_selection.FILENAME).write_bytes(_encode({
            'contract': component_selection.SCHEMA, 'roles': selected, 'componentManifestSha256': manifest_sha256,
        }))
        staged.rename(output)
    installed = {name: pin for role in present for name, pin in parts[role]['files'].items()}
    return {'root': str(output), 'roles': list(selected), 'componentManifestSha256': manifest_sha256,
            'runtimeSourceSha256': digest(_catalogue(installed)),
            'executorSourceSha256': manifest['executorSourceSha256'], 'liveQualified': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('build', 'install', 'verify'):
        command = commands.add_parser(name)
        command.add_argument('--distribution' if name == 'build' else '--directory', type=Path, required=True)
        command.add_argument('--manifest-sha256', required=True)
        if name != 'verify':
            command.add_argument('--output', type=Path, required=True)
        if name == 'install':
            command.add_argument('--with', dest='selected', action='append', choices=component_selection.OPTIONAL,
                                 required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'build':
            result = build(args.distribution, args.manifest_sha256, args.output)
            result = {'directory': str(args.output), 'components': {role: part['artifact']
                       for role, part in result['components'].items()}}
        elif args.command == 'install':
            result = install(args.directory, args.manifest_sha256, args.output, args.selected)
        else:
            manifest = verify(args.directory, args.manifest_sha256)
            result = {'status': 'verified', 'executorSourceSha256': manifest['executorSourceSha256']}
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(json.dumps({'status': 'unverified', 'reason': str(error)}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
