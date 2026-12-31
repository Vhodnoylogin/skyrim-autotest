"""Print the edition-specific fragment for an external Autotest config."""
import argparse
import hashlib
import json
from pathlib import Path

def fragment(edition):
    if edition not in ('se','vr'):
        raise ValueError('Choose se or vr')
    folder=Path(__file__).resolve().parent/edition
    manifest=folder/'manifest.json'
    dll=folder/'AutotestRiften.dll'
    raw=manifest.read_bytes()
    sha=hashlib.sha256(dll.read_bytes()).hexdigest()
    provider=json.loads(raw)['exports']['sample']['providerModule']
    if provider['basename']!=dll.name or provider['sha256']!=sha:
        raise ValueError('DLL differs from manifest')
    return dict(game_edition=edition,
                test_extensions=[dict(path=str(manifest),sha256=hashlib.sha256(raw).hexdigest())],
                staged_plugins=[dict(source=str(dll),destination='SKSE/Plugins/'+dll.name,sha256=sha)])

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--edition',required=True,choices=('se','vr'))
    print(json.dumps(fragment(parser.parse_args().edition),indent=2))
