"""Build the Skyrim SE 1.7.104 native wait scope with x64 MSVC and a local CommonLibSSE-NG 9.1 SDK."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_layout import source


# Compile the translation units needed by this plugin. No prebuilt CommonLib,
# VR driver, network fetch, CMake installation or post-build copy into Data.
SOURCES = """
    RE/B/BSAtomic RE/B/BSHandleRefObject RE/B/BSPointerHandle RE/G/GRefCountImpl
    RE/M/Main RE/N/NiPoint3 RE/N/NiRefObject RE/P/PlayerCamera RE/P/PlayerCharacter
    RE/S/ScriptEventSourceHolder RE/S/SkyrimVM RE/U/UI RE/V/VirtualMachine
    REL/IDDB REL/Module REL/Relocation REL/Version
    REX/W32 SKSE/API SKSE/Interfaces SKSE/Logger SKSE/Trampoline
""".split()
FLAGS = """
    /nologo /Brepro /std:c++latest /permissive- /Zc:preprocessor /Zc:__cplusplus /utf-8
    /bigobj /EHsc /MD /Oi /O1 /Gy /Gw /DNDEBUG /DWINVER=0x0601 /D_WIN32_WINNT=0x0601
    /DENABLE_SKYRIM_SE=1 /DENABLE_SKYRIM_AE=1 /DHAS_SKYRIM_MULTI_TARGETING=1
    /DSPDLOG_COMPILED_LIB /DSPDLOG_FMT_EXTERNAL /DUNICODE /D_UNICODE /DNOMINMAX
    /DWIN32_LEAN_AND_MEAN /Iinclude
""".split()
SYSTEM = 'advapi32 bcrypt D3D11 d3dcompiler dbghelp DXGI ole32 version kernel32 user32 shell32 shlwapi oleaut32'


def build(commonlib, prefix, output):
    cl = shutil.which('cl.exe')
    if not cl or os.name != 'nt':
        raise ValueError('Use an x64 MSVC developer command prompt')
    if output.exists() or output.is_relative_to(commonlib) or output.is_relative_to(prefix):
        raise ValueError('Use a fresh build directory outside the SDK')
    output.parent.mkdir(parents=True, exist_ok=True)
    dll = 'AutotestSEWait.dll'
    with tempfile.TemporaryDirectory(prefix='se-wait-', dir=output.parent) as work:
        folder = Path(work)
        environment = {**os.environ, 'TEMP': work, 'TMP': work}

        def run(*args):
            subprocess.run(args, cwd=commonlib, check=True, env=environment, stdout=sys.stderr)

        test = folder / 'scope.exe'
        run(cl, '/nologo', '/std:c++20', '/EHsc', '/W4', '/WX', '/I' + str(source('native/wait/WaitScope.h').parent),
            source('tests/native/se_wait_scope.cpp'), f'/Fo{folder}/', f'/Fe:{test}')
        run(test)
        includes = [prefix / 'include', prefix / 'include/directxtk', source('native/observation/SEGameWindow.h').parent]
        flags = [*FLAGS, '/DCOMMONLIB_VERSION="9.1.0"', *['/I' + str(p) for p in includes],
                 f'/Fo{folder}/', '/FISKSE/Impl/PCH.h', f'/Fp{folder}/commonlib.pch']
        run(cl, *flags, '/c', '/YcSKSE/Impl/PCH.h', 'src/REL/Version.cpp')
        files = [f'src/{s}.cpp' for s in SOURCES if s != 'REL/Version']
        run(cl, *flags, '/c', '/YuSKSE/Impl/PCH.h', '/MP2', *files, source('native/wait/SEWait.cpp'))
        objects = [folder / (Path(s).name + '.obj') for s in [*SOURCES, 'SEWait']]
        libs = [prefix / 'lib' / (name + '.lib') for name in ('spdlog', 'fmt', 'DirectXTK')]
        binary = folder / dll
        archive = folder / 'common.lib'
        run(Path(cl).with_name('lib.exe'), '/nologo', f'/OUT:{archive}', *objects[:-1])
        run(cl, '/nologo', '/LD', objects[-1], archive, f'/Fe:{binary}', '/link', '/Brepro',
            '/INCREMENTAL:NO', '/OPT:REF,ICF', f'/IMPLIB:{folder}/wait.lib',
            *libs, *(name + '.lib' for name in SYSTEM.split()))
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        ready = folder / 'ready'
        ready.mkdir()
        binary.replace(ready / dll)
        for notice in ('COPYING.txt', 'EXCEPTIONS.md'):
            (ready / notice).write_bytes((commonlib / notice).read_bytes().replace(b'\r\n', b'\n'))
        ready.rename(output)
        return {'dll': str(output / dll), 'sha256': digest}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commonlib', type=Path, required=True)
    parser.add_argument('--prefix', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.commonlib.resolve(strict=True), args.prefix.resolve(strict=True),
                           args.output.resolve())))
