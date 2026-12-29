"""Reacquire pinned external source and build it with our file-control adapter.

All downloaded source, SDK headers and compiler outputs live outside Git in the configured external runtime directory.
Only our protocol and transformation instructions belong in this repository.
Requires Microsoft Visual Studio C++ desktop tools (MSVC, Windows SDK).
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request

from . import vr_driver
from .storage import atomic_json, atomic_write, sha


LIMIT = 2 * 1024 * 1024


def compilation_sources(build, catalogue):
    """Only declared flat translation units participate, never a directory glob."""
    sources = [build / name for name in vr_driver.translation_units(catalogue)]
    if not sources or any(not p.is_file() or p.is_symlink() for p in sources):
        raise ValueError('Declared driver compilation source unavailable')
    return sources


def replace_function(text, signature, body):
    start = text.index(signature)
    opening = text.index('{', start + len(signature))
    depth = 1
    cursor = opening + 1
    while depth:
        depth += (text[cursor] == '{') - (text[cursor] == '}')
        cursor += 1
    return text[:opening] + '{\n' + body + '\n}' + text[cursor:]


def _materialize(cache, build, name, digest, url, offline):
    if os.path.lexists(cache / name):
        data = vr_driver.read_pinned(cache, name, digest, LIMIT)
    else:
        if offline:
            raise FileNotFoundError('Missing pinned driver input in offline cache: ' + name)
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read(LIMIT + 1)
        if len(data) > LIMIT or hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError('Pinned source hash/size mismatch: ' + name)
        atomic_write(cache / name, data)
    # Stage the bytes that were checked, independently of later cache changes.
    (build / name).write_bytes(data)


def prepare(runtime, *, offline=False):
    """Stage only verified inputs in a new directory. Never reuse transformed sources."""
    inputs, catalogue = vr_driver.source_inputs()
    vr_driver.translation_units(catalogue)
    base = Path(runtime) / 'dependencies'
    cache, output = base / 'driver-source-files', base / 'driver-build'
    for path in (base, cache, output):
        path.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('Redirected driver build directory: ' + str(path))
    build = Path(tempfile.mkdtemp(prefix='stage-', dir=output))
    raw = f"https://raw.githubusercontent.com/{vr_driver.REPOSITORY}/{catalogue['commit']}/"
    jobs = [(name, digest, raw + name) for name, digest in catalogue['files'].items()]
    jobs.append(('openvr_driver.h', vr_driver.BUILD['sdkHeaderSha256'], vr_driver.SDK_HEADER))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda job: _materialize(cache, build, *job, offline), jobs))
    for name in ('autotest_protocol.h', 'driver_protocol_v2.h'):
        (build / name).write_bytes(inputs[name])
    _adapt(build)
    return build, catalogue


def _adapt(build):
    device = build / 'csampledevicedriver.cpp'
    text = device.read_text(encoding='utf-8-sig')
    text = '#include "autotest_protocol.h"\n' + text
    text = replace_function(text, 'vr::DriverPose_t CSampleDeviceDriver::GetPose()', 'return autotest::Pose(0);')
    text = replace_function(text, 'void CSampleDeviceDriver::RunFrame()', '''auto frame=autotest::Read();
if (m_unObjectId != vr::k_unTrackedDeviceIndexInvalid) {
    auto pose=autotest::PoseFor(frame,0);
    vr::VRServerDriverHost()->TrackedDevicePoseUpdated(m_unObjectId,pose,sizeof(vr::DriverPose_t));
    autotest::Applied(frame,0,true);
}''')
    device.write_text(text, encoding='utf-8')
    controller = build / 'csamplecontrollerdriver.cpp'
    text = '#include "autotest_protocol.h"\n' + controller.read_text(encoding='utf-8-sig')
    text = text.replace('m_ulPropertyContainer = vr::k_ulInvalidPropertyContainer;',
                        'm_ulPropertyContainer = vr::k_ulInvalidPropertyContainer;\n    for (auto &h:HButtons) h=0;\n    for (auto &h:HAnalog) h=0;\n    m_compHaptic=0;')
    # The upstream ZIP omits its referenced profile. Reuse the installed SteamVR
    # Vive profile, matching the device's advertised controller_type.
    text = text.replace('{null}/input/mycontroller_profile.json', '{htc}/input/vive_controller_profile.json')
    text = re.sub(r'^\s*vr::VRDriverInput\(\)->CreateBooleanComponent\([^\n]*"/input/trigger/value"[^\n]*\);', '', text, flags=re.MULTILINE)
    text = text.replace('// Analog handles', 'vr::VRProperties()->SetInt32Property(m_ulPropertyContainer, vr::Prop_Axis1Type_Int32, vr::k_eControllerAxis_Trigger);', 1)
    text = replace_function(text, 'vr::DriverPose_t CSampleControllerDriver::GetPose()', 'return autotest::Pose(ControllerIndex);')
    body = '''auto frame=autotest::Read();
auto &d=frame.devices[ControllerIndex];
bool successful=autotest::SupportedComponents(d);
const int bits[15]={0,1,2,3,4,5,6,7,-1,-1,-1,33,-1,32,32};
for (int i=0; i<15; ++i) {
    if (i==12) continue; // trigger scalar has a separate handle
    bool pressed=bits[i]>=0 && ((i==14 ? d.touched : d.pressed) & (1ULL << bits[i]));
    if (HButtons[i]) successful &= vr::VRDriverInput()->UpdateBooleanComponent(HButtons[i], pressed, 0)==vr::VRInputError_None;
    else if (pressed) successful=false;
}
for(int i=0;i<3;++i) successful &= HAnalog[i] && vr::VRDriverInput()->UpdateScalarComponent(HAnalog[i],(float)d.axes[i],0)==vr::VRInputError_None;
if (m_unObjectId != vr::k_unTrackedDeviceIndexInvalid) {
    auto pose=autotest::PoseFor(frame,ControllerIndex);
    vr::VRServerDriverHost()->TrackedDevicePoseUpdated(m_unObjectId,pose,sizeof(vr::DriverPose_t));
    autotest::Applied(frame,ControllerIndex,successful);
}'''
    text = replace_function(text, 'void CSampleControllerDriver::RunFrame()', body)
    controller.write_text(text, encoding='utf-8')


def _compiler():
    vswhere = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    vs = subprocess.check_output([str(vswhere), '-latest', '-products', '*', '-requires',
                                  'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
                                  '-property', 'installationPath'], text=True, timeout=20).strip()
    if not vs:
        raise RuntimeError('Visual Studio MSVC desktop component is not installed')
    # Only the fixed Microsoft environment script uses the shell. Paths, flags and
    # compiler inputs are passed directly to cl.exe, including paths with spaces.
    dump = subprocess.check_output(
        ['cmd.exe', '/d', '/u', '/c', 'call VsDevCmd.bat -arch=amd64 -host_arch=amd64 >nul && set'],
        cwd=Path(vs) / 'Common7/Tools', timeout=90).decode('utf-16-le')
    env = dict((k.upper(), v) for k, v in (line.split('=', 1) for line in dump.splitlines()
                                           if '=' in line and not line.startswith('=')))
    for name in ('CL', '_CL_', 'LINK', '_LINK_'):
        env.pop(name, None)
    compiler = Path(env['VCTOOLSINSTALLDIR']) / 'bin/Hostx64/x64/cl.exe'
    if not compiler.is_file():
        raise RuntimeError('Actual compiler identity unavailable')
    return vs, compiler, env


def build(runtime, *, offline=False):
    """Developer build with an explicit external runtime. Never stage into the game."""
    if vr_driver.bundled():
        raise RuntimeError('The installed VR core already contains its pinned adapter')
    stage, pins = prepare(Path(runtime).resolve(), offline=offline)
    output = stage.parent
    files = compilation_sources(stage, pins)
    vs, compiler, env = _compiler()
    command = [str(compiler), '/nologo', '/Bv', '/std:c++17', '/EHsc', '/O2', '/LD', '/Brepro',
               '/DWIN32', '/D_WINDOWS', '/I.', *[p.name for p in files],
               '/link', '/Brepro', '/OUT:driver_null.dll', 'user32.lib']
    names = [*pins['files'], 'openvr_driver.h', 'autotest_protocol.h', 'driver_protocol_v2.h']
    transformed = {name: sha(stage / name) for name in names}
    with (stage / 'build.log').open('wb') as log:
        subprocess.run(command, cwd=stage, env=env, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=300)
    if any(sha(stage / name) != digest for name, digest in transformed.items()):
        raise RuntimeError('A driver build input changed during compilation')
    adapter = (stage / 'driver_null.dll').read_bytes()
    manifest = {**vr_driver.BUILD, 'source': vr_driver.SOURCE + '.git', 'sdkHeader': vr_driver.SDK_HEADER,
                'sourceFileHashes': pins['files'], 'dllSha256': hashlib.sha256(adapter).hexdigest(),
                'visualStudio': vs, 'buildDirectory': str(stage), 'compilationSources': [p.name for p in files],
                'transformedInputs': transformed, 'compiler': {'path': str(compiler), 'sha256': sha(compiler)},
                'command': command, 'buildLogSha256': sha(stage / 'build.log')}
    atomic_json(stage / 'manifest.json', manifest)
    # If a reader sees a mixed pair, its digest check fails before use.
    atomic_write(output / 'driver_null.dll', adapter, replace=True)
    atomic_json(output / 'manifest.json', manifest)
    return manifest


def main(*, offline=False):
    from . import runner
    print(json.dumps(build(runner.ROOT, offline=offline), indent=2))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    print(json.dumps(build(args.runtime, offline=args.offline), indent=2))
