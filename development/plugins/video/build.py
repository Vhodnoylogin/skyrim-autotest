"""Build the independent recorder without Python or FFmpeg binaries."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
DEV = HERE.parents[1]
sys.path.insert(0, str(DEV))
from tools.build_distribution import write_archive
sys.path.insert(0, str(HERE/'src/main'))
from AutotestVideo import VERSION


def build(folder):
    folder = Path(folder).resolve()
    if any((p/'.git').exists() for p in (folder, *folder.parents)):
        raise ValueError('Choose a build directory outside Git')
    folder.mkdir(parents=True, exist_ok=True)
    target = folder/f'Skyrim-Autotest-Video-{VERSION}.zip'
    entries = {f'SKSE/AutotestVideo/{file.name}':file.read_bytes() for file in
               (HERE/'src/main/AutotestVideo.py', HERE/'README.md', DEV.parent/'LICENSE')}
    write_archive(target, entries, exclusive=True)
    with ZipFile(target) as z:
        if z.testzip() or {name:z.read(name) for name in z.namelist()} != entries:
            raise ValueError('The recorder ZIP differs from source')
    return {'archive':target.name, 'sha256':hashlib.sha256(target.read_bytes()).hexdigest()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    print(json.dumps(build(parser.parse_args().output)))
