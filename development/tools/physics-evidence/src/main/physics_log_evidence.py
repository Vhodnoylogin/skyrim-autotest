"""Summarize copied CBPC and FSMP logs. A log line cannot prove a live contact."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re

_UPDATE = re.compile(r'(.+?) - (Male|Female) - Thing\.update\(\) (.+?) - Diff: (\S+) (\S+) (\S+) - Collision: (yes|no) - CheckCount: (\d+)')
_SENT = re.compile(r'Sending cbpc event for node:(.+?) actor:(?:0x)?([0-9A-Fa-f]{1,8})')
_BIND = re.compile(r'ConfigMap\[(.+)\] = (\S+) =')
_VALUE = re.compile(r'config\[([^]]+)\]\[([^]]+)\] = (.+)')
_PAIR = re.compile(r'\[([^]]+)\] \[I\] OK: constraint between object (.+?) <-> (.+)')


def observation(text, provider):
    if provider == 'fsmp':
        if m := _PAIR.fullmatch(text):
            return dict(kind='constraint-created', logTime=m[1], nodes=[m[2], m[3]])
        return
    if (m := _SENT.fullmatch(text)) and int(m[2], 16):
        return dict(kind='event-sent', node=m[1], actorFormId=int(m[2], 16))
    if m := _BIND.fullmatch(text):
        return dict(kind='configuration-binding', node=m[1], group=m[2])
    if m := _VALUE.fullmatch(text):
        return dict(kind='configuration-entry', group=m[1], key=m[2], valueText=m[3])
    if m := _UPDATE.fullmatch(text):
        try:
            diff = list(map(float, m.group(4, 5, 6)))
            count = int(m[8])
        except ValueError:
            return
        if all(map(math.isfinite, diff)):
            return dict(kind='node-update', actorLabel=m[1], sex=m[2], node=m[3],
                        diff=diff, collisionReported=m[7] == 'yes', checkCount=count)


def collect(directory, provider, filename):
    path = directory / filename
    result = dict(provider=provider, source=filename, actorFormId=None, producerFrame=None,
                  contactPairStatus='unavailable', absenceProven=False, rows=[])
    if not path.is_file():
        return dict(result, status='unavailable', reason='missing-log')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for number, raw in enumerate(stream, 1):
            digest.update(raw)
            text = raw.decode('utf-8-sig', 'replace').strip()
            row = observation(text, provider)
            if row:
                result['rows'].append(dict(line=number, **row))
    return dict(result, sha256=digest.hexdigest(),
                status='partial' if result['rows'] else 'unavailable')


def inspect(directory):
    return dict(cbpc=collect(directory, 'cbpc', 'CBPC-Collision.log'),
                fsmp=collect(directory, 'fsmp', 'hdtsmp64.log'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Directory with completed copies of solver logs')
    args = parser.parse_args()
    if not args.directory.is_dir():
        parser.error('Expected a directory with copied log files')
    print(json.dumps(inspect(args.directory), allow_nan=False))
