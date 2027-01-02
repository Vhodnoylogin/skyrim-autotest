"""Bundle a tested inspector and the SDK used to build it. Never read a save."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import argparse
import re
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2] / 'products/plugins/save-inspector'
EXE = 'AutotestSaveInspector.exe'


def package(build, output):
    if output.is_relative_to(ROOT.parents[3]):
        raise ValueError('Choose an output directory outside this checkout')
    cache = (build/'CMakeCache.txt').read_text(encoding='utf8').splitlines()
    def path(name):
        value, = [line.split('=',1)[1] for line in cache if line.startswith(name+':')]
        return Path(value).resolve(strict=True)
    if path('CMAKE_HOME_DIRECTORY') != ROOT:
        raise ValueError('Build comes from a different checkout')
    binary = build/'Release'/EXE
    version = subprocess.check_output([binary,'--version'], text=True).strip()
    cmake = (ROOT/'CMakeLists.txt').read_text(encoding='utf8')
    if not re.fullmatch(r'\d+\.\d+\.\d+', version) or f'VERSION {version} LANGUAGES' not in cmake:
        raise ValueError('Mismatched program version')
    notice = (path('AUTOTEST_JSON_INCLUDE').parent/'LICENSE.MIT').read_bytes()
    if sha256(notice).hexdigest()!='86b998c792894ccb911a1cb7994f7a9652894e7a094c0b5e45be2f553f45cf14':
        raise ValueError('Unexpected nlohmann/json notice')
    files = {EXE:binary.read_bytes(), 'START-HERE.md':(ROOT/'START-HERE.md').read_bytes(),
             'LICENSE':(ROOT.parents[3]/'LICENSE').read_bytes(),
             'licenses/nlohmann-json/LICENSE.MIT':notice,'sdk/README.md':(ROOT/'SDK.md').read_bytes()}
    for name in ('CMakeLists.txt','src/main/Inventory.cpp','src/main/include/autotest/Inventory.h'):
        files['sdk/'+name]=(ROOT/name).read_bytes().replace(b'\r\n',b'\n')
    stream = BytesIO()
    with ZipFile(stream,'w') as z:
        for name, data in sorted(files.items()):
            member = ZipInfo(name, (2027,1,2,0,0,0))
            member.create_system=0
            member.external_attr=0x20
            z.writestr(member,data,compress_type=ZIP_DEFLATED,compresslevel=9)
    with ZipFile(stream) as z:
        if z.namelist()!=sorted(files) or any(z.read(n)!=data for n,data in files.items()):
            raise ValueError('ZIP verification failed')
    target=output/f'Skyrim-Autotest-Save-Inspector-{version}.zip'
    output.mkdir(parents=True,exist_ok=True)
    with target.open('xb') as f:
        f.write(stream.getvalue())
    print(sha256(target.read_bytes()).hexdigest(),target)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--build',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    package(args.build.resolve(strict=True),args.output.resolve())
