"""Derive an isolated diagnostic tree from FSMP 4.1.1. Never edit an installation."""
import hashlib
import json
from pathlib import Path
import shutil
import sys

HERE=Path(__file__).resolve().parents[2]/'products/plugins/fsmp/src/diagnostic'
BASE='2215ec3ba09adf0843a3291ed0437a6ca6d385e2'
PINS={
    'src/hdtSkyrimPhysicsWorld.cpp':'b20c3c582a35cf4cf50939e9ec532f5f0dd81060ca3481fb1fa61ed027bfea19',
    'src/hdtSkinnedMesh/hdtSkinnedMeshWorld.cpp':'3a61d19674c53beff4c29cf2b198f13b3e446edc229c2392d2b6998dc941806c',
    'src/hdtSkinnedMesh/hdtSkinnedMeshBone.h':'c14c4938851ecbf8259bc14ba263be989ff5abbe9d4eb69a753c8158d28bede8',
    'src/hdtSkyrimBone.h':'cc16fc03b746911c4e630b6a9aa4925c18c187a9a160bcc33200669d77056015',
    'src/hdtSkinnedMesh/hdtSkinnedMeshAlgorithm.cpp':'e2e5da1b2f82482c8d26fb54381bfb71f179e1f161ba4aabc1d970e144a6f5a5',
}
EXPORT='''
extern "C" __declspec(dllexport) const fsmp_probe::Interface* AutotestContactApi001() noexcept
{
    static const fsmp_probe::Interface api{fsmp_probe::abi,sizeof(fsmp_probe::Frame),
                                          fsmp_probe::owner,fsmp_probe::solved};
    return &api;
}
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage(source, destination):
    source=source.resolve(strict=True)
    destination=destination.resolve()
    if destination.exists() or destination.is_relative_to(source):
        raise ValueError('Select a new external directory')
    for name,pin in PINS.items():
        if sha(source/name)!=pin:
            raise ValueError('Unexpected FSMP input '+name)
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns('.git'))
    for name,pin in PINS.items():
        if sha(destination/name)!=pin:
            raise ValueError('Unstable FSMP input '+name)
    additions=[HERE/'Record.h',HERE.parent/'main/ContactApi.h']
    for path in additions:
        target=destination/'src'/path.name
        if target.exists():
            raise ValueError('Conflicting diagnostic header')
        shutil.copyfile(path,target)
    for name,include,anchor,update,tail in [
        ('hdtSkyrimPhysicsWorld.cpp','Record.h','auto offset = applyTranslationOffset();',
         'fsmp_probe::begin(offset);',EXPORT),
        ('hdtSkinnedMesh/hdtSkinnedMeshWorld.cpp','../Record.h','btDiscreteDynamicsWorldMt::solveConstraints(solverInfo);',
         'fsmp_probe::afterSolve(*m_dispatcher1);','')]:
        path=destination/'src'/name
        content=path.read_text(encoding='utf-8-sig')
        if content.count(anchor)!=1:
            raise ValueError('Unrecognized FSMP anchor')
        content=content.replace('namespace hdt\n',f'#include "{include}"\n\nnamespace hdt\n',1)
        if f'#include "{include}"' not in content:
            raise ValueError('Missing FSMP namespace')
        content=content.replace(anchor,anchor+'\n\t\t'+update)
        path.write_bytes(('// Skyrim Autotest diagnostic copy: observe before manifold cleanup.\n'+content+tail).encode())
    report=dict(base=BASE,inputs=PINS,outputs={name:sha(destination/name)
                for name in [*PINS,*('src/'+p.name for p in additions)]})
    (destination/'autotest-provenance.json').write_text(json.dumps(report,indent=2))


if __name__=='__main__':
    stage(Path(sys.argv[1]),Path(sys.argv[2]))
