"""Check fresh portable extraction and wheel installation outside Git, no game launch."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile
import zipfile


def call(args, cwd, env=None, expected=0, *, timeout=60):
    result = subprocess.run(args,cwd=cwd,env=env,capture_output=True,text=True,timeout=timeout)
    if result.returncode != expected:
        raise RuntimeError(str(args) + '\n' + result.stdout + result.stderr)
    return result.stdout


def archive_sources(path):
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len({entry.filename.casefold() for entry in entries}) != len(entries):
            raise RuntimeError('Duplicate package path: ' + path.name)
        return {entry.filename: hashlib.sha256(archive.read(entry)).hexdigest() for entry in entries}


def check_archive_sources(portable, kit, wheel, expected):
    portable_files = archive_sources(portable)
    if portable_files != expected:
        raise RuntimeError('Portable contents differ from the complete source manifest')
    kit_expected = dict(expected)
    for name in ('START-HERE.md', 'PROMPT.txt', 'test-plan.example.json'):
        kit_expected[name] = expected['agent-kit/' + name]
    if archive_sources(kit) != kit_expected:
        raise RuntimeError('Agent kit contents differ from the portable source and mirrored guide')
    wheel_files = archive_sources(wheel)
    if any(wheel_files.get(name) != digest for name, digest in expected.items()
           if name.startswith('skyrim_autotest/')):
        raise RuntimeError('Wheel package bytes differ from the portable executor')
    package = PurePosixPath('skyrim_autotest')
    def root_sources(entries):
        return {name for name in entries if PurePosixPath(name).parent == package
                and PurePosixPath(name).suffix in ('.py', '.h', '.json')}

    if root_sources(wheel_files) != root_sources(expected):
        raise RuntimeError('Wheel and portable executor root source catalogues differ')
    if wheel_files.get('skyrim_autotest/docs/dependencies.json') != expected['dependencies.json']:
        raise RuntimeError('Wheel acquisition manifest differs from the portable recipe')


def check_snapshot_example(portable, work, cwd, env, configurations):
    # The generator accepts an MZ header. This is a packaging fixture, never a
    # compiled provider or evidence that a native plugin can load in Skyrim.
    fixture = work / 'synthetic-provider'
    fixture.mkdir()
    dll = fixture / 'AutotestExampleObserver.dll'
    dll.write_bytes(b'MZ synthetic ABI packaging fixture; not a PE image\n')
    dll_sha256 = hashlib.sha256(dll.read_bytes()).hexdigest()
    recipe = portable / 'tools/prepare_owned_snapshot_example.py'
    checks = []
    for edition, configuration in configurations:
        output = work / ('example-' + edition)
        call([sys.executable, str(recipe), '--edition', edition, '--dll', str(dll),
              '--output', str(output)], cwd, env)
        manifest_path = output / 'example.manifest.json'
        manifest_bytes = manifest_path.read_bytes()
        generated = json.loads(manifest_bytes)
        fragment = json.loads((output / 'example.config-fragment.json').read_text(encoding='utf-8'))
        expected_module = {'basename': dll.name, 'sha256': dll_sha256}
        expected_stage = {'source': str(dll), 'destination': 'SKSE/Plugins/' + dll.name,
                          'sha256': dll_sha256}
        expected_pin = {'path': str(manifest_path), 'sha256': hashlib.sha256(manifest_bytes).hexdigest()}
        export = generated['exports']['player']
        if (generated['abiVersion'] != 1 or generated['editions'] != [edition]
                or export['responseContract'] != 'owned-snapshot-v2' or export['providerModule'] != expected_module
                or fragment['game_edition'] != edition or fragment['staged_plugins'] != [expected_stage]
                or fragment['test_extensions'] != [expected_pin]):
            raise RuntimeError(f'Portable {edition} ABI example generated incorrect pins or contract')
        operator_config = output / 'offline-config.json'
        operator = {**configuration, **fragment}
        operator['staged_plugins'] = [*configuration.get('staged_plugins', ()), *fragment['staged_plugins']]
        operator['test_extensions'] = [*configuration.get('test_extensions', ()), *fragment['test_extensions']]
        operator_config.write_text(json.dumps(operator), encoding='utf-8')
        command = [sys.executable, str(portable / 'run.py'), '--config', str(operator_config), 'config-check',
                   '--scenario', str(output / 'example.scenario.json')]
        proof = json.loads(call(command, cwd, env))
        if (proof.get('configurationValid') is not True or proof.get('scenarioValid') is not True
                or proof.get('extensionSteps') != 2 or proof.get('reservedRestarts') != 0):
            raise RuntimeError(f'Portable {edition} ABI example failed its two-step offline admission')
        plan = proof['testExtensionPlan']
        operation, = plan['operations']
        if (plan['abiVersion'] != generated['abiVersion'] or plan['liveAdmission'] != 'pending'
                or operation['manifestSha256'] != expected_pin['sha256'] or operation['operation'] != 'player'
                or operation['effect'] != 'read' or operation['provider']['module'] != expected_module
                or len(operation['steps']) != proof['extensionSteps']):
            raise RuntimeError(f'Portable {edition} ABI example reported an incorrect extension plan')
        checks.append(f'portable-{edition}-synthetic-snapshot-example')

        # A semantically identical edit must still invalidate the exact frozen bytes.
        manifest_path.write_bytes(manifest_bytes + b'\n')
        try:
            refusal = json.loads(call(command, cwd, env, expected=2))
            if refusal.get('result') != 'blocked' or 'differs from its pin' not in refusal.get('reason', ''):
                raise RuntimeError(f'Portable {edition} ABI example did not report the changed manifest pin')
        finally:
            manifest_path.write_bytes(manifest_bytes)
        incompatible = output / 'other-provider.dll'
        incompatible.write_bytes(b'MZ different synthetic provider bytes\n')
        staged = {**expected_stage, 'source': str(incompatible),
                  'sha256': hashlib.sha256(incompatible.read_bytes()).hexdigest()}
        conflict = {**operator, 'staged_plugins': [*operator['staged_plugins'][:-1], staged]}
        operator_config.write_text(json.dumps(conflict), encoding='utf-8')
        try:
            refusal = json.loads(call(command, cwd, env, expected=2))
            if (refusal.get('result') != 'blocked' or
                    refusal.get('reason') != 'Staged DLL SHA-256 conflicts with the test extension provider pin: ' + dll.name):
                raise RuntimeError(f'Portable {edition} ABI example accepted contradictory staged provider pins')
        finally:
            operator_config.write_text(json.dumps(operator), encoding='utf-8')
        checks.append(f'portable-{edition}-snapshot-manifest-tamper-refused')
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution',type=Path,required=True)
    parser.add_argument('--work',type=Path,required=True)
    args = parser.parse_args()
    dist = args.distribution.resolve()
    work = args.work.resolve()
    if work.exists():
        raise ValueError('Use a new empty external work directory')
    if any((p/'.git').exists() for p in [work,*work.parents]):
        raise ValueError('Check output must be outside Git')
    work.mkdir(parents=True)
    manifest = json.loads((dist/'manifest.json').read_text())
    for entry in manifest['artifacts']:
        if hashlib.sha256((dist/entry['name']).read_bytes()).hexdigest() != entry['sha256']:
            raise RuntimeError('Artifact hash mismatch: '+entry['name'])
    names = [entry['name'] for entry in manifest['artifacts']]
    portable_archive, = [dist / name for name in names if name.endswith('-portable.zip')]
    kit_archive, = [dist / name for name in names if name.endswith('-agent-kit.zip')]
    wheel_archive, = [dist / name for name in names if name.endswith('.whl')]
    check_archive_sources(portable_archive, kit_archive, wheel_archive, manifest['sourceFiles'])
    portable = work/'portable'
    portable.mkdir()
    with zipfile.ZipFile(portable_archive) as archive:
        archive.extractall(portable)
    empty = work/'empty'
    empty.mkdir()
    env = dict(os.environ)
    env.pop('PYTHONPATH',None)
    env['PYTHONUTF8']='1'
    checks = []
    def verify(label,command, *, timeout=60):
        call(command,empty,env,timeout=timeout)
        checks.append(label)
    for name in ('RuntimeFixtures.cpp', 'RuntimeFixtures.h', 'PhotographyReadback.cpp', 'PhotographyReadback.h',
                 'EngineHitWitness.cpp', 'EngineHitWitness.h', 'EngineHitBuffer.h', 'InventoryMenuReadback.cpp',
                 'InventoryMenuReadback.h', 'InventoryFocusEvidence.h', 'InventoryListEvidence.h',
                 'NPCPersistence.cpp', 'NPCPersistence.h',
                 'CharacterCollision.h',
                 'PapyrusText.h', 'ModalPapyrusText.h', 'VRDeviceProvenance.inl'):
        relative='native/devbench/'+name
        if hashlib.sha256((portable/relative).read_bytes()).hexdigest()!=manifest['sourceFiles'][relative]:
            raise RuntimeError('Native integration input missing or changed: '+relative)
    checks.append('portable-owned-native-integration-inputs')
    adapter = 'integrations/codex-voice-bridge.js'
    if hashlib.sha256((portable/adapter).read_bytes()).hexdigest() != manifest['sourceFiles'][adapter]:
        raise RuntimeError('Portable voice host adapter missing or changed')
    checks.append('portable-buffered-voice-host-adapter')
    verify('portable-native-recipe-unrelated-cwd',[sys.executable,str(portable/'tools/apply_devbench_fixture_provider.py'),'--help'])
    verify('portable-hit-witness-recipe-unrelated-cwd',
           [sys.executable, str(portable/'tools/apply_devbench_136_hit_witness.py'), '--help'])
    verify('portable-combined-se-recipe-unrelated-cwd',
           [sys.executable, str(portable/'tools/apply_devbench_136_se_combined.py'), '--help'])
    verify('portable-vr-devbench-recipe-unrelated-cwd',
           [sys.executable, str(portable/'tools/apply_devbench_136_arraydecode.py'), '--help'])
    verify('portable-vr-provenance-recipe-unrelated-cwd',
           [sys.executable, str(portable/'tools/apply_devbench_139_vr_provenance.py'), '--help'])
    verify('portable-capture-event-recipe-unrelated-cwd',
           [sys.executable, str(portable/'tools/apply_devbench_136_capture_events.py'), '--help'])
    for source in ('native/examples/OwnedSnapshotExample.cpp', 'native/photography/SEPhotographyObserver.cpp',
                   'native/observation/OwnedSnapshotProvider.h', 'native/observation/SKSETaskThread.h',
                   'native/observation/SEGameWindow.h', 'native/observation/SEDirectPump.h',
                   'native/observation/SEDirectPumpImage.h', 'native/observation/SEPumpPermit.h',
                   'native/observation/SEExistingHandle.h', 'native/observation/VRInitialWorld.h',
                   'native/observation/SELocomotionObserver.cpp',
                   'native/observation/SELookObserver.cpp', 'native/observation/SELookGeometry.h',
                   'native/observation/SECameraObserver.cpp', 'native/observation/SECameraBasis.h',
                   'tests/native/se_camera_observer.cpp',
                   'native/observation/VRSaveMappingObserver.cpp', 'tests/native/owned_snapshot_example.cpp',
                   'tools/native/owned_snapshot_example.xmake.lua', 'tools/native/owned_snapshot_example.lock'):
        if hashlib.sha256((portable/source).read_bytes()).hexdigest() != manifest['sourceFiles'][source]:
            raise RuntimeError('Portable observer source missing or changed: ' + source)
    verify('portable-owned-snapshot-example-recipe',
           [sys.executable, str(portable/'tools/prepare_owned_snapshot_example.py'), '--help'])
    verify('portable-vr-direct-pickup-recipe',
           [sys.executable, str(portable/'tools/prepare_vr_pickup_binding.py'), '--help'])
    verify('portable-version-unrelated-cwd',[sys.executable,str(portable/'run.py'),'--version'])
    verify('portable-agent-guide',[sys.executable,str(portable/'run.py'),'guide'])
    qualification = call([sys.executable, str(portable/'run.py'), 'qualify-run', '--edition', 'se',
                          '--run-directory', str(empty/'no-run')], empty, env, expected=2)
    if json.loads(qualification).get('qualification') != 'not-qualified' or (empty/'no-run').exists():
        raise RuntimeError('Portable qualification did not reject a missing archive read-only')
    checks.append('portable-read-only-qualification')
    verify('portable-init-unrelated-cwd',[sys.executable,str(portable/'run.py'),'init','--directory',str(work/'config')])
    config = work/'config/config.json'
    value=json.loads(config.read_text())
    for key in ('runtime','mo2','game','mods','profiles','overwrite','bridge_token','openvr_paths','skse_logs'):
        value[key]=str(work/'environment'/key)
    value['fixture_dir']=str(work/'environment/fixture')
    config.write_text(json.dumps(value),encoding='utf-8')
    verify('portable-config-check',[sys.executable,str(portable/'run.py'),'--config',str(config),'config-check'])
    verify('portable-vr-startup-scenario', [sys.executable, str(portable/'run.py'), '--config', str(config),
                                          'config-check', '--scenario', str(config.with_name('startup.json'))])
    verify('portable-empty-status',[sys.executable,str(portable/'run.py'),'--config',str(config),'status'])
    verify('portable-se-init',[sys.executable,str(portable/'run.py'),'init','--edition','se','--directory',str(work/'seconfig')])
    se_config = work / 'seconfig' / 'config.json'
    se_value = json.loads(se_config.read_text(encoding='utf-8'))
    for key in ('runtime', 'mo2', 'game', 'mods', 'profiles', 'overwrite', 'bridge_token', 'skse_logs'):
        se_value[key] = str(work / 'se-environment' / key)
    se_value['se_new_game_ui'] = True
    se_config.write_text(json.dumps(se_value), encoding='utf-8')
    verify('portable-se-inventory-equipment-scenario',
           [sys.executable, str(portable/'run.py'), '--config', str(se_config), 'config-check',
            '--scenario', str(se_config.with_name('se-inventory-equipment.scenario.json'))])
    se_value['se_motion'] = {'devbenchSha256': 'a' * 64, 'locomotionSha256': 'b' * 64}
    se_config.write_text(json.dumps(se_value), encoding='utf-8')
    verify('portable-se-movement-hold-scenario',
           [sys.executable, str(portable/'run.py'), '--config', str(se_config), 'config-check',
            '--scenario', str(se_config.with_name('se-movement-hold.scenario.json'))])
    se_value['se_look'] = {'devbenchSha256': 'a' * 64, 'observerSha256': 'c' * 64}
    se_config.write_text(json.dumps(se_value), encoding='utf-8')
    verify('portable-se-aim-pickup-scenario',
           [sys.executable, str(portable/'run.py'), '--config', str(se_config), 'config-check',
            '--scenario', str(se_config.with_name('se-aim-pickup.scenario.json'))])
    checks.extend(check_snapshot_example(portable, work, empty, env, (('se', se_value), ('vr', value))))
    for directory, name in ((se_config.parent, 'se-full-cycle.scenario.json'),
                            (config.parent, 'vr-direct-pickup.scenario.json'),
                            (config.parent, 'vr-full-cycle.scenario.json'),
                            (config.parent, 'vr-physical-cycle.scenario.json'),
                            (config.parent, 'vr-hardware-owner-pickup.scenario.json')):
        relative = 'skyrim_autotest/examples/' + name
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != manifest['sourceFiles'][relative]:
            raise RuntimeError('Init qualification scenario missing or changed: ' + name)
    checks.append('portable-per-edition-qualification-scenarios')
    kit = work / 'agent-kit'
    with zipfile.ZipFile(kit_archive) as archive:
        archive.extractall(kit)
    for name in ('START-HERE.md', 'PROMPT.txt', 'test-plan.example.json'):
        if (kit / name).read_bytes() != (portable / 'agent-kit' / name).read_bytes():
            raise RuntimeError('Agent kit prompt/template differs from pinned portable source')
    verify('agent-kit-unrelated-cwd',[sys.executable,str(kit/'run.py'),'--version'])
    verify('agent-kit-plan-review',[sys.executable,str(kit/'run.py'),'review-plan','--plan',str(kit/'test-plan.example.json'),'--output',str(work/'plan-review.json')])
    child=subprocess.run([sys.executable,str(portable/'run.py'),'init','--directory',str(work/'config')],cwd=empty,env=env,capture_output=True,text=True,timeout=10)
    if child.returncode != 2:
        raise RuntimeError('Init must refuse overwriting existing config')
    checks.append('init-refuses-overwrite')
    installed=work/'installed'
    call([sys.executable,'-m','pip','install','--no-index','--no-deps','--target',str(installed),str(wheel_archive)],empty,env)
    catalogue_command = '''
import json
from pathlib import Path
import sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from skyrim_autotest import executor_sources
print(json.dumps(executor_sources.catalogue(executor_sources.read(root / 'skyrim_autotest'))))
'''
    catalogues = [json.loads(call([sys.executable, '-I', '-B', '-c', catalogue_command, str(package)],
                                  empty, env))
                  for package in (portable, kit, installed)]
    if not catalogues[0] or catalogues[1:] != [catalogues[0], catalogues[0]]:
        raise RuntimeError('Installed wheel and extracted executors report different source catalogues')
    bootstrap='import sys; sys.path.insert(0,sys.argv[1]); from skyrim_autotest.cli import main; raise SystemExit(main(sys.argv[2:]))'
    verify('wheel-isolated-version',[sys.executable,'-I','-c',bootstrap,str(installed),'--version'])
    verify('wheel-isolated-guide',[sys.executable,'-I','-c',bootstrap,str(installed),'guide'])
    verify('wheel-isolated-init',[sys.executable,'-I','-c',bootstrap,str(installed),'init','--directory',str(work/'wheelconfig')])
    verify('wheel-isolated-config',[sys.executable,'-I','-c',bootstrap,str(installed),'--config',str(config),'config-check'])
    verify('wheel-isolated-status',[sys.executable,'-I','-c',bootstrap,str(installed),'--config',str(config),'status'])
    if not (installed/'skyrim_autotest/agent-kit/PROMPT.txt').is_file():
        raise RuntimeError('Wheel is missing vendor-neutral agent instructions')
    abi_doc = (installed/'skyrim_autotest/docs/test-extension-abi.md').read_bytes()
    for role in ('manifest', 'scenario'):
        name = f'test-extension-load-order.{role}.json'
        if b'(../examples/' + name.encode('ascii') + b')' not in abi_doc or not (
                installed/'skyrim_autotest/examples'/name).is_file():
            raise RuntimeError('Wheel ABI documentation does not link to its shipped example: ' + name)
    if hashlib.sha256((installed/'skyrim_autotest'/adapter).read_bytes()).hexdigest() != manifest['sourceFiles'][adapter]:
        raise RuntimeError('Wheel voice host adapter missing or changed')
    for module in ('voice_listener', 'voice_inbox', 'voice_operator'):
        companion='import sys;sys.path.insert(0,sys.argv[1]);from skyrim_autotest.'+module+' import main;raise SystemExit(main(["--help"]))'
        verify('wheel-isolated-'+module,[sys.executable,'-I','-c',companion,str(installed)])
    review = ('import sys; sys.path.insert(0, sys.argv[1]); from skyrim_autotest.run_review import main; '
              'raise SystemExit(main(["skyrim_autotest.run_review", "--help"]))')
    verify('wheel-isolated-run-review', [sys.executable, '-I', '-c', review, str(installed)])
    # Execute tests from the freshly extracted source, never the checkout.
    test='import sys,unittest;sys.path.insert(0,sys.argv[1]);suite=unittest.defaultTestLoader.discover(sys.argv[1]+"/tests");r=unittest.TextTestRunner(verbosity=1).run(suite);raise SystemExit(not r.wasSuccessful())'
    verify('fresh-portable-regression-suite',[sys.executable,'-I','-c',test,str(portable)],timeout=180)
    result={'schemaVersion':1,'result':'passed','checks':checks,'artifacts':manifest['artifacts'],'work':str(work)}
    (work/'checks.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))

if __name__=='__main__':
    main()
