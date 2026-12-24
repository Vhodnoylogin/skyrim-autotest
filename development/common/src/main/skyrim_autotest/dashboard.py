"""Local Skyrim launch board."""
import argparse
from contextlib import closing, contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import uuid

DEFAULT_DB = Path.home() / '.skyrim-autotest' / 'launch-board.sqlite3'
APPLICATION_ID = 0x53415442
SCHEMA_VERSION = 1
SCHEMA = """CREATE TABLE IF NOT EXISTS notices (
    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
    requester TEXT NOT NULL, build TEXT NOT NULL, edition TEXT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1)),
    CHECK (edition IN ('se', 'vr'))
)"""


class LaunchQueued(ValueError):
    def __init__(self, position):
        self.position = position
        super().__init__(f'Launch request is queued at position {position}. Wait for your turn.')


def admission_status(ahead):
    return 'ready' if ahead == 0 else 'queued'

def _connect(path, *, create=True):
    path = Path(path).expanduser()
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=10)
    else:
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            application_id = connection.execute('PRAGMA application_id').fetchone()[0]
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if application_id == APPLICATION_ID and version == SCHEMA_VERSION:
                return connection
            existing_object = connection.execute(
                "SELECT 1 FROM sqlite_schema LIMIT 1"
            ).fetchone()
            if not create or application_id or version or existing_object is not None:
                raise ValueError('Invalid Autotest board file')
            connection.execute(SCHEMA)
            connection.execute(f'PRAGMA application_id = {APPLICATION_ID}')
            connection.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        return connection
    except (ValueError, sqlite3.Error):
        connection.close()
        raise

@contextmanager
def exclusive_session():
    if os.name != 'nt':
        yield
        return
    from .native import Busy, SessionMutex

    try:
        with SessionMutex():
            yield
    except Busy as error:
        raise ValueError('The Skyrim test session is busy. Wait for restoration before changing the queue.') from error


def _snapshot(connection):
    rows = connection.execute(
        'SELECT id, requester, build, edition FROM notices WHERE closed = 0 ORDER BY sequence'
    )
    return [dict(row, status=admission_status(index), position=index)
            for index, row in enumerate(rows)]

def operate(database, action, *, id=None, requester=None, build=None, edition=None):
    if action not in {'post', 'list', 'close'}:
        raise ValueError('Unknown board action')
    if action != 'list':
        if not isinstance(id, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}', id) is None:
            raise ValueError('Invalid request ID')
        values = [requester] if action == 'close' else [requester, build]
        if any(not isinstance(value, str) or not value.strip() or len(value) > 160
               or not value.isprintable()
               for value in values):
            raise ValueError('Invalid requester or build')
    if action == 'post' and edition not in ('se', 'vr'):
        raise ValueError('The game edition must be se or vr')
    guard = exclusive_session() if action == 'close' else nullcontext()
    with guard, closing(_connect(database, create=action != 'close')) as connection, connection:
        if action == 'list':
            return {'schemaVersion': 1, 'notices': _snapshot(connection)}
        connection.execute('BEGIN IMMEDIATE')
        existing = connection.execute('SELECT * FROM notices WHERE id = ?', (id,)).fetchone()
        if action == 'post':
            if existing is None:
                connection.execute(
                    'INSERT INTO notices(id, requester, build, edition) VALUES (?, ?, ?, ?)',
                    (id, requester, build, edition),
                )
            elif (existing['requester'], existing['build'], existing['edition']) != (requester, build, edition):
                raise ValueError('Conflicting request ID')
        else:
            if existing is None or existing['requester'] != requester:
                raise ValueError('Unknown request ID or requester')
            connection.execute('UPDATE notices SET closed = 1 WHERE id = ?', (id,))
        current = connection.execute(
            'SELECT * FROM notices WHERE id = ?', (id,)
        ).fetchone()
        if current['closed']:
            result = {key: current[key] for key in ('id', 'requester', 'build', 'edition')}
            result.update(status='closed', position=None)
        else:
            result = next(row for row in _snapshot(connection) if row['id'] == id)
        return {'schemaVersion': 1, 'request': result}

def require_turn(database, id, requester, edition):
    try:
        with closing(_connect(database, create=False)) as connection:
            notice = next((row for row in _snapshot(connection) if row['id'] == id), None)
    except (OSError, sqlite3.Error) as error:
        raise ValueError('Cannot read the specified launch board: ' + str(error)) from error
    if notice is None or notice['requester'] != requester or notice['edition'] != edition:
        raise ValueError('No matching open launch request for this requester and edition')
    if notice['status'] != 'ready':
        raise LaunchQueued(notice['position'])
    return notice


def withdraw(notice, edition):
    """Release only our unpublished automatic ticket, even if another caller holds the game."""
    database, identity, requester = notice
    with closing(_connect(database, create=False)) as db, db:
        db.execute('UPDATE notices SET closed=1 WHERE id=? AND requester=? AND edition=?',
                   (identity, requester, edition))


def await_turn(edition, requester, build, *, timeout=1800):
    """One auto-generated notice for an installed edition. No game lock while waiting."""
    identity = f'{edition}-{uuid.uuid4().hex}'
    notice = DEFAULT_DB, identity, requester
    end = time.monotonic() + timeout
    previous = None
    try:
        row = operate(DEFAULT_DB, 'post', id=identity, requester=requester, build=build, edition=edition)['request']
        while True:
            if row['status'] == 'closed':
                raise ValueError('Launch cancelled on Dashboard')
            if row['position'] != previous:
                previous = row['position']
                print(json.dumps({'dashboard': row}), file=sys.stderr, flush=True)
            if row['status'] == 'ready':
                return notice
            if timeout == 0:
                raise LaunchQueued(row['position'])
            if time.monotonic() >= end:
                raise ValueError('Dashboard wait expired before launch')
            time.sleep(.5)
            rows = operate(DEFAULT_DB, 'list')['notices']
            row = next((item for item in rows if item['id'] == identity), {'status': 'closed'})
    except BaseException:
        if previous is not None:
            withdraw(notice, edition)
        raise


def render(notices):
    if not notices:
        return 'No open launch requests.'
    lines = ['POSITION  STATE   GAME  REQUESTER / BUILD / ID']
    for row in notices:
        lines.append(f"{row['position']:>8}  {row['status']:<6}  "
                     f"Skyrim {row['edition'].upper():<2}  "
                     f"{row['requester']} / {row['build']} / {row['id']}")
    return '\n'.join(lines)

def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest dashboard')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('watch', help='Follow the shared SE and VR queue until Ctrl+C')
    post = commands.add_parser('post')
    listing = commands.add_parser('list')
    listing.add_argument('--json', action='store_true')
    close = commands.add_parser('close')
    for command in (post, close):
        command.add_argument('--id', required=True)
        command.add_argument('--requester', required=True)
    post.add_argument('--build', required=True)
    post.add_argument('--edition', required=True, choices=('se', 'vr'))
    args = vars(parser.parse_args(argv))
    database = args.pop('db')
    action = args.pop('action')
    json_listing = args.pop('json', False)
    try:
        if action == 'watch':
            last = None
            while True:
                rows = operate(database, 'list')['notices']
                if rows != last:
                    print(time.strftime('%H:%M:%S'), render(rows), sep='\n', flush=True)
                    last = rows
                time.sleep(1)
        record = operate(database, action, **args)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(render(record['notices']) if action == 'list' and not json_listing else
          json.dumps(record, ensure_ascii=True))
    return 0
