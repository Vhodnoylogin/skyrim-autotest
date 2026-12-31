"""Build the standalone scenario and report from shared receipt readers."""
from pathlib import Path
import sys
import hashlib

here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]))
from tools.build_distribution import write_archive

def build(folder):
    files=[here/'README.md',here/'stress.py',here/'analyze.py',here.parent/'riften/report.py',here.parents[2]/'LICENSE']
    target=Path(folder)/'Skyrim-Autotest-Stress-0.1.0.zip'
    write_archive(target,{'Stress/'+f.name:f.read_bytes() for f in files},exclusive=True)
    print(hashlib.sha256(target.read_bytes()).hexdigest())

if __name__=='__main__':
    build(sys.argv[1])
