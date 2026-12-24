"""Prepare an exact stock Skyrim VR control-map patch outside the checkout."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'autotest/src/main' if (ROOT / 'autotest/src/main').is_dir() else ROOT
if not __package__:
    sys.path.insert(0, str(MAIN))

from skyrim_autotest.vr_pickup_binding import DESTINATION, SHA256, STOCK_SHA256


# The first four tab-delimited fields are event, keyboard, mouse, and gamepad.
# Only field 5, Vive primary, changes. Preserve tabs, line endings and every other row.
_STOCK_ACTIVATE = re.compile(
    rb'(?m)^Activate\t+0x12\t+0xff\t+0x1000\t+(?P<primary>0xff)'
    rb'\t+0xff\t+0x07\t+0xff\t+0x20\t+0xff\t+'
)


def render(stock):
    if sha256(stock).hexdigest() != STOCK_SHA256:
        raise ValueError('Input is not the exact stock Skyrim VR controlmapvr.txt')
    rows = list(_STOCK_ACTIVATE.finditer(stock))
    if len(rows) != 1:
        raise ValueError('Expected one exact stock Main Gameplay Activate binding')
    begin, end = rows[0].span('primary')
    candidate = stock[:begin] + b'0x20' + stock[end:]
    if sha256(candidate).hexdigest() != SHA256:
        raise ValueError('Prepared control map differs from the reviewed one-token change')
    return candidate


def _external_output(path):
    path = path.expanduser().absolute()
    for ancestor in (path, *path.parents):
        if (ancestor.is_symlink()
                or ancestor.exists() and getattr(ancestor.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('Control map output cannot traverse links or reparse points')
    path = path.resolve()
    if path.is_relative_to(ROOT) or any((p / '.git').exists() for p in (path, *path.parents)):
        raise ValueError('Control map output must be outside Git and the distribution')
    return path


def prepare(source, output, *, full_cycle=False):
    output = _external_output(output)
    candidate = render(source.expanduser().read_bytes())
    output.mkdir(parents=True, exist_ok=False)
    controlmap = output / 'controlmapvr.txt'
    with controlmap.open('xb') as stream:
        stream.write(candidate)
    fragment = {'staged_plugins': [
        {'source': str(controlmap), 'destination': DESTINATION, 'sha256': SHA256},
    ]}
    config = output / 'vr-pickup-binding.config-fragment.json'
    with config.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(fragment, indent=2) + '\n')
    if full_cycle:
        from skyrim_autotest.qualification_run import packaged_scenario

        scenario = packaged_scenario('vr', direct_vive=True)
        with (output / 'vr-full-cycle-direct.scenario.json').open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(scenario, indent=2) + '\n')
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True, help='Extracted stock controlmapvr.txt from Skyrim_VR - Main.bsa')
    parser.add_argument('--output', type=Path, required=True, help='New external directory for the candidate and staging fragment')
    parser.add_argument('--full-cycle', action='store_true', help='Derive the direct variant from this package full-cycle scenario')
    args = parser.parse_args()
    try:
        print(prepare(args.source, args.output, full_cycle=args.full_cycle))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
