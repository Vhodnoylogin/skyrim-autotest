"""Build an external two-edition benchmark kit from SDK prepare outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from tools.build_distribution import write_archive

PINS = {
    'se': 'f8acd9ce8a3918907e3ac2eb4a1f36b7f65fefbd81ab3b090d552607e1187174',
    'vr': '4d615529a4c28df5e734ba1538de82ade3114afc5cc00eaa6e71c25cd84e94a5',
}

def build(se, vr, output):
    entries = {p.name:p.read_bytes() for p in (HERE/'route.py', HERE/'report.py',
                HERE/'README.md', HERE/'configure.py', HERE.parents[2]/'LICENSE')}
    version = json.loads((HERE/'plugin.json').read_bytes())['version']
    for edition, source in [('se',se),('vr',vr)]:
        config = json.loads((source/'config-fragment.json').read_bytes())
        pin, = config['test_extensions']
        stage, = config['staged_plugins']
        raw = (source/'manifest.json').read_bytes()
        record = json.loads(raw)
        dll = Path(stage['source']).read_bytes()
        if not (config['game_edition']==edition and record['id']=='autotest.riften'
                and record['version']==version and hashlib.sha256(raw).hexdigest()==pin['sha256']
                and hashlib.sha256(dll).hexdigest()==PINS[edition]==stage['sha256']
                ==record['exports']['sample']['providerModule']['sha256']):
            raise ValueError('Wrong benchmark inputs for '+edition)
        entries[edition+'/manifest.json']=raw
        entries[edition+'/AutotestRiften.dll']=dll
    target=output/('Skyrim-Autotest-Riften-'+version+'.zip')
    write_archive(target,{'Riften/'+k:v for k,v in entries.items()},exclusive=True)
    with ZipFile(target) as z:
        if z.testzip() or {k[7:]:z.read(k) for k in z.namelist()}!=entries:
            raise ValueError('Invalid archive')
    print(hashlib.sha256(target.read_bytes()).hexdigest())

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('se','vr','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    build(**vars(parser.parse_args()))
