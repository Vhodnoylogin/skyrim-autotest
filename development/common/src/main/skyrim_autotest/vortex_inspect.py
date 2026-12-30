"""Check a Vortex export against a separately selected local Data directory."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath


def verify(snapshot, game, edition, profile, plugins):
    game = game.resolve(strict=True)
    expected = {'se': 'skyrimse', 'vr': 'skyrimvr'}[edition]
    if (snapshot['schema'] != 'skyrim-autotest/vortex-inspection/1'
            or snapshot['game'] != expected or snapshot['profile'] != profile
            or not snapshot['instance'] or Path(snapshot['root']) != game):
        raise ValueError('Vortex game or profile mismatch')
    root = game / 'Data'
    if root.resolve(strict=True) != root or not root.is_dir():
        raise ValueError('Unexpected Data directory')
    enabled = snapshot['enabled']
    if not enabled or any(mod['type'] != '' for mod in enabled):
        raise ValueError('Only ordinary Data deployments are supported')
    sources = {mod['source'] for mod in enabled}
    seen = set()
    for item in snapshot['files']:
        rel = PureWindowsPath(item['rel'])
        if (item['type'] != '' or item['source'] not in sources or rel in seen
                or rel.anchor or not rel.parts or '..' in rel.parts or ':' in str(rel)
                or any(part.endswith((' ', '.')) or PureWindowsPath(part).is_reserved()
                       for part in rel.parts)):
            raise ValueError('Invalid Data entry')
        seen.add(rel)
        path = root.joinpath(*rel.parts)
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('Unexpected file target')
        with path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != item['sha256']:
            raise ValueError('Deployed bytes differ for '+str(rel))
    if not seen:
        raise ValueError('Empty deployment')
    active = [line.strip()[1:].casefold() for line in plugins.read_text(encoding='utf-8-sig').splitlines()
              if line.strip().startswith('*')]
    names = []
    last = -1
    for row in snapshot['plugins']:
        name = row['name'].casefold()
        if (type(row['index']) is not int or row['index'] <= last or
                PureWindowsPath(name) not in seen or not name.endswith(('.esp','.esm','.esl'))):
            raise ValueError('Unknown or unordered enabled plugin')
        names.append(name)
        last = row['index']
    if active != names or len(active) != len(set(active)):
        raise ValueError('Active plugins differ from the Vortex inventory')
    return dict(edition=edition, profile=profile, verifiedFiles=len(seen), explicitPlugins=names,
                launchChecked=False)


def main(argv):
    parser = argparse.ArgumentParser(prog='skyrim-autotest vortex-inspect')
    parser.add_argument('inventory', type=Path)
    parser.add_argument('--plugins', required=True, type=Path)
    parser.add_argument('--game', required=True, type=Path)
    parser.add_argument('--edition', required=True, choices=('se','vr'))
    parser.add_argument('--profile', required=True)
    args = parser.parse_args(argv)
    try:
        result = verify(json.loads(args.inventory.read_bytes()), args.game, args.edition, args.profile, args.plugins)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result))
    return 0
