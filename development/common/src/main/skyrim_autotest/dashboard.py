"""One FIFO for installed runs and external tests sharing the same Windows session."""
import argparse
from contextlib import closing, contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import uuid

from . import mo2_downloads
from .process_names import GAME_NAMES, VR_ACTIVE_NAMES, VR_NAMES

QUEUE_VERSION = '0.5.5'
SHORT = ('request', 'status', 'acquire', 'release', 'cancel')
OCCUPANT = 'CREATE TABLE IF NOT EXISTS occupant (slot INTEGER PRIMARY KEY, id TEXT, mode TEXT, owner INTEGER)'
DEFAULT_DB = Path.home() / '.skyrim-autotest' / 'launch-board.sqlite3'
APPLICATION_ID = 0x53415442
SCHEMA_VERSION = 1
SCHEMA = """CREATE TABLE IF NOT EXISTS notices (
    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
    requester TEXT NOT NULL, build TEXT NOT NULL, edition TEXT NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1)),
    CHECK (edition IN ('se', 'vr'))
)"""


class QueueWaitExpired(ValueError):
    """Expiry before dispatch. Never assert withdrawal until the database confirms it."""

    def __init__(self, identity, phase, timeout):
        super().__init__(f'Launch Queue wait expired after {timeout}s before launch ({phase})')
        self.identity, self.phase, self.timeout = identity, phase, timeout
        self.withdrawn = False

    def result(self):
        status = 'Automatic request withdrawn' if self.withdrawn else 'Check the outstanding request'
        return dict(result='blocked', reason=f'{self}. {status}. No MO2 or game launch was attempted.',
                    code='queue_wait_expired', launchNoticeClosed=self.withdrawn, launchAttempts=[],
                    queueWait=dict(id=self.identity, phase=self.phase, timeoutSeconds=self.timeout,
                                   withdrawn=self.withdrawn))


class LaunchQueued(ValueError):
    def __init__(self, position):
        self.position = position
        super().__init__(f'Launch request is queued at position {position}. Wait for your turn.')


def admission_status(ahead):
    return 'ready' if ahead == 0 else 'queued'

def _connect(path, *, create=True, readonly=False):
    path = Path(path).expanduser()
    if readonly:
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    elif create:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=10)
    else:
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            connection.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
            application_id = connection.execute('PRAGMA application_id').fetchone()[0]
            version = connection.execute('PRAGMA user_version').fetchone()[0]
            if application_id == APPLICATION_ID and version == SCHEMA_VERSION:
                return connection
            existing_object = connection.execute(
                "SELECT 1 FROM sqlite_schema LIMIT 1"
            ).fetchone()
            if readonly or not create or application_id or version or existing_object is not None:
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


def _lock_path(connection):
    # The empty sidecar only carries an OS lock. It survives process isolation and
    # releases on crash without a timeout or access to another client's PID.
    return Path(connection.execute('PRAGMA database_list').fetchone()['file'] + '.session')


def _locked(path):
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0)) as check:
            check.execute('PRAGMA user_version')
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
            return True
        raise
    return False


def _snapshot(connection):
    rows = connection.execute(
        'SELECT id, requester, build, edition FROM notices WHERE closed = 0 ORDER BY sequence'
    )
    notices = [dict(row, status=admission_status(index), position=index)
               for index, row in enumerate(rows)]
    # Older SE/VR clients use the same notices. Their own mutex remains authoritative.
    if notices and connection.execute("SELECT 1 FROM sqlite_schema WHERE name='occupant'").fetchone():
        head = notices[0]
        slot = connection.execute('SELECT mode FROM occupant WHERE id=?', (head['id'],)).fetchone()
        if slot:
            head['status'] = slot['mode'] if slot['mode'] == 'acquired' or _locked(_lock_path(connection)) else 'recovery'
    return notices


def _list(database):
    try:
        Path(database).expanduser().stat()
    except FileNotFoundError:
        return []
    with closing(_connect(database, readonly=True)) as db, db:
        db.execute('BEGIN')
        return _snapshot(db)

def operate(database, action, *, id=None, requester=None, build=None, edition=None, restored=False):
    if action not in {'post', 'list', 'close'}:
        raise ValueError('Unknown board action')
    if action == 'list':
        return {'schemaVersion': 1, 'notices': _list(database)}
    if not isinstance(id, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}', id) is None:
        raise ValueError('Invalid request ID')
    values = [requester] if action == 'close' else [requester, build]
    if any(not isinstance(value, str) or not value.strip() or len(value) > 160
           or not value.isprintable() for value in values):
        raise ValueError('Invalid requester or build')
    if action == 'post' and edition not in ('se', 'vr'):
        raise ValueError('The game edition must be se or vr')
    guard = exclusive_session() if action == 'close' else nullcontext()
    with guard, closing(_connect(database, create=action != 'close')) as connection, connection:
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
            if not existing['closed']:
                head = _snapshot(connection)[0]
                if head['id'] == id and head['status'] == 'acquired':
                    raise ValueError('Use release with the original token after restoration')
                if head['id'] == id and head['status'] in ('running', 'held'):
                    if connection.execute('SELECT owner FROM occupant WHERE id=?', (id,)).fetchone()[0] != os.getpid():
                        raise ValueError('The active Dashboard owner must finish this test')
                if head['id'] == id and head['status'] == 'recovery':
                    if not restored:
                        raise ValueError('Restore this session before confirming close with --restored')
                    if os.name == 'nt' and (busy := _busy_processes()):
                        raise ValueError('Stand still in use: ' + ', '.join(busy))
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

def short_call(database, action, *, token, restored=False, **fields):
    """A caller retains its token, never a live process. Only a fresh grant permits launch."""
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('Expected a private 32-character lowercase hex token')
    identity = 'ext-' + hashlib.sha256(token.encode('ascii')).hexdigest()
    if action == 'request':
        row = operate(database, 'post', id=identity, **fields)['request']
        return dict(row, canLaunch=False)
    with closing(_connect(database, create=False)) as db, db:
        db.execute('BEGIN' if action == 'status' else 'BEGIN IMMEDIATE')
        ticket = db.execute('SELECT * FROM notices WHERE id=?', (identity,)).fetchone()
        if not ticket:
            raise ValueError('Unknown ticket')
        if ticket['closed']:
            return dict(id=identity, status='closed', position=None, canLaunch=False)
        row = next(item for item in _snapshot(db) if item['id'] == identity)
        row['canLaunch'] = False
        state = row['status']
        if action == 'status' or (action == 'acquire' and state != 'ready'):
            return row
        if action == 'cancel':
            if state not in ('queued', 'ready'):
                raise ValueError('Cannot cancel an active ticket. Restore and release it.')
        else:
            if action == 'release' and (state != 'acquired' or not restored):
                raise ValueError('Release requires an acquired ticket and --restored')
            with exclusive_session():
                if _locked(_lock_path(db)):
                    raise ValueError('Another session is still active')
                if busy := _busy_processes():
                    return dict(row, busy=busy, mo2Downloads=mo2_downloads.current(busy))
                if action == 'acquire':
                    db.execute(OCCUPANT)
                    # Older clients see recovery without a sidecar lock. Even a legacy
                    # close --restored must not advance a live short-call reservation.
                    db.execute("""CREATE TRIGGER IF NOT EXISTS protect_acquired
                        BEFORE UPDATE OF closed ON notices
                        WHEN NEW.closed=1 AND EXISTS (
                            SELECT 1 FROM occupant WHERE id=OLD.id AND mode='acquired')
                        BEGIN SELECT RAISE(ABORT, 'Use Dashboard release'); END""")
                    db.execute("INSERT OR REPLACE INTO occupant VALUES (1, ?, 'acquired', NULL)", (identity,))
                    return dict(row, status='acquired', canLaunch=True)
                db.execute("DELETE FROM occupant WHERE id=? AND mode='acquired'", (identity,))
        db.execute('UPDATE notices SET closed=1 WHERE id=?', (identity,))
        return dict(row, status='closed', position=None)


def require_turn(database, id, requester, edition, *, claiming=False):
    try:
        notice = next((row for row in _list(database) if row['id'] == id), None)
    except (OSError, sqlite3.Error) as error:
        raise ValueError('Cannot read the specified launch board: ' + str(error)) from error
    if notice is None or notice['requester'] != requester or notice['edition'] != edition:
        raise ValueError('No matching open launch request for this requester and edition')
    if notice['position']:
        raise LaunchQueued(notice['position'])
    if notice['status'] != 'ready' and (claiming or notice['status'] != 'running'):
        raise ValueError('Launch request is already claimed or requires recovery')
    return notice


@contextmanager
def claim(notice, edition, mode='running'):
    """Caller holds SessionMutex. Never advance a crashed or unrestored session."""
    db, identity, _ = notice
    head = require_turn(*notice, edition, claiming=True)
    with closing(_connect(db, create=False)) as connection, closing(sqlite3.connect(_lock_path(connection))) as lock:
        lock.execute('BEGIN EXCLUSIVE')
        with connection:
            connection.execute('BEGIN IMMEDIATE')
            if _snapshot(connection)[:1] != [head]:
                raise ValueError('Dashboard turn changed before ownership')
            connection.execute(OCCUPANT)
            connection.execute('INSERT OR REPLACE INTO occupant VALUES (1,?,?,?)', (identity, mode, os.getpid()))
        yield dict(head, status=mode)


def withdraw(notice, edition):
    """Release only our unpublished automatic ticket, even if another caller holds the game."""
    database, identity, requester = notice
    with closing(_connect(database, create=False)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if any(row['id'] == identity and row['status'] not in ('ready', 'queued') for row in _snapshot(db)):
            return False
        return db.execute('UPDATE notices SET closed=1 WHERE id=? AND requester=? AND edition=? AND closed=0',
                          (identity, requester, edition)).rowcount == 1


def withdraw_waiter(notice, edition, error):
    """Preserve the ticket ID on expiry even if SQLite cannot confirm withdrawal."""
    try:
        closed = withdraw(notice, edition)
    except (OSError, sqlite3.Error, ValueError):
        if not isinstance(error, QueueWaitExpired):
            raise
        closed = False
    if isinstance(error, QueueWaitExpired):
        error.withdrawn = closed


def await_turn(edition, requester, build, *, timeout=1800, database=None):
    """One auto-generated notice for an installed edition. No game lock while waiting."""
    identity = f'{edition}-{uuid.uuid4().hex}'
    database = database or DEFAULT_DB
    notice = database, identity, requester
    end = time.monotonic() + timeout
    previous = None
    try:
        row = operate(database, 'post', id=identity, requester=requester, build=build, edition=edition)['request']
        while True:
            if row['status'] == 'closed':
                raise ValueError('Launch cancelled on Dashboard')
            if row['position'] != previous:
                previous = row['position']
                print(json.dumps({'dashboard': row}), file=sys.stderr, flush=True)
            remaining = end - time.monotonic()
            if timeout > 0 and remaining <= 0:
                raise QueueWaitExpired(identity, 'queue', timeout)
            if row['status'] == 'ready':
                return notice
            if timeout == 0:
                raise LaunchQueued(row['position'])
            time.sleep(min(.5, remaining))
            rows = _list(database)
            row = next((item for item in rows if item['id'] == identity), {'status': 'closed'})
    except BaseException as error:
        if previous is not None:
            withdraw_waiter(notice, edition, error)
        raise


def _busy_processes():
    from . import native
    names = GAME_NAMES | VR_ACTIVE_NAMES | {'modorganizer.exe', 'bridgeprobe.exe'}
    processes = native.processes()
    if not any(p['pid'] == 4 for p in processes):
        raise ValueError('Incomplete Windows process view. Use a host terminal for an external reservation.')
    return [f"{p['name']} ({p['pid']})" for p in processes if p['name'].casefold() in names]


def hold(database, edition, requester, build, timeout):
    """External tools keep this terminal open until their own cleanup is confirmed."""
    if os.name != 'nt' or timeout < 0:
        raise ValueError('External reservations require Windows and a non-negative timeout')
    _busy_processes()  # Refuse a sandbox with a private process list before joining the queue.
    end = time.monotonic() + timeout
    notice = await_turn(edition, requester, build, timeout=timeout, database=database)
    granted = False
    try:
        previous = None
        while busy := _busy_processes():
            remaining = end - time.monotonic()
            if remaining <= 0:
                raise ValueError('Stand still busy. No reservation granted.')
            previous = mo2_downloads.wait_host(busy, previous, remaining)
            require_turn(*notice, edition)
        with exclusive_session():
            if _busy_processes():
                raise ValueError('Stand changed. No reservation granted.')
            with claim(notice, edition, 'held') as ticket:
                granted = True
                print(json.dumps({'request': ticket}), flush=True)
                print('Keep this terminal open. Type restored after cleanup.', file=sys.stderr, flush=True)
                for line in sys.stdin:
                    if line.strip() != 'restored':
                        print('Expected restored. Reservation retained.', file=sys.stderr, flush=True)
                    elif busy := _busy_processes():
                        print('Still active: ' + ', '.join(busy), file=sys.stderr, flush=True)
                    else:
                        return operate(database, 'close', id=notice[1], requester=requester)
                raise ValueError('Lost controller. Recover the stand before closing this reservation.')
    finally:
        if not granted:
            withdraw(notice, edition)


def render(notices):
    if not notices:
        return 'No open launch requests.'
    lines = ['POSITION  STATE     GAME       REQUESTER / BUILD / ID']
    for row in notices:
        lines.append(f"{row['position']:>8}  {row['status']:<8}  "
                     f"Skyrim {row['edition'].upper():<2}  "
                     f"{row['requester']} / {row['build']} / {row['id']}")
    return '\n'.join(lines)


def _display(rows, downloads):
    lines = [render(rows)]
    for row in downloads:
        details = ' '.join(f'{k}={row[k]}' for k in mo2_downloads.COUNTS if row.get(k))
        reason = row.get('reason', '')
        lines.append(f"MO2 ({row['pid']}) downloads {row['state']} {details or reason}".rstrip())
    return '\n'.join(lines)


def _watch(database, viewer):
    """Exactly one live viewer per board, independent of jobs and their lock."""
    viewer.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(viewer, timeout=0)) as lock:
        try:
            lock.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            print('Dashboard is already open.', render(_list(database)), sep='\n')
            return 0
        print('Skyrim Autotest Dashboard | SE + VR', database, 'Ctrl+C closes this viewer only.', sep='\n')
        last = None
        while True:
            rows = _list(database)
            downloads = mo2_downloads.current()
            key = rows, mo2_downloads.changed_key(downloads)
            if key != last:
                print(time.strftime('%H:%M:%S'), _display(rows, downloads), sep='\n', flush=True)
                last = key
            mo2_downloads.wait(downloads, 1)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest dashboard')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    parser.add_argument('--version', action='version', version=QUEUE_VERSION)
    commands = parser.add_subparsers(dest='action', required=True)
    for name in SHORT:
        command = commands.add_parser(name)
        command.add_argument('--token', required=True)
        if name == 'request':
            command.add_argument('--requester', required=True)
            command.add_argument('--build', required=True)
            command.add_argument('--edition', required=True, choices=('se', 'vr'))
        if name == 'release':
            command.add_argument('--restored', action='store_true')
    commands.add_parser('watch', help='Follow the shared SE and VR queue until Ctrl+C')
    transfers = commands.add_parser('downloads', help='Observe one MO2 without reserving, launching or closing it')
    transfers.add_argument('--pid', type=int, required=True)
    transfers.add_argument('--timeout', type=int, default=0, help='Wait up to 3600 seconds for downloads to settle')
    post = commands.add_parser('post')
    reserve = commands.add_parser('hold', help='Reserve the stand for an external test until you type restored')
    reserve.add_argument('--timeout', type=int, default=1800, help='Maximum wait in seconds before acquisition')
    listing = commands.add_parser('list')
    listing.add_argument('--json', action='store_true')
    close = commands.add_parser('close')
    close.add_argument('--restored', action='store_true', help='Confirm completed recovery of your interrupted run')
    for command in (post, close, reserve):
        command.add_argument('--requester', required=True)
    for command in (post, close):
        command.add_argument('--id', required=True)
    for command in (post, reserve):
        command.add_argument('--build', required=True)
        command.add_argument('--edition', required=True, choices=('se', 'vr'))
    args = vars(parser.parse_args(argv))
    database = args.pop('db').expanduser().resolve()
    viewer = Path(str(database) + '.viewer')
    action = args.pop('action')
    json_listing = args.pop('json', False)
    try:
        if action == 'watch':
            return _watch(database, viewer)
        if action == 'downloads':
            row = mo2_downloads.for_pid(**args)
            print(json.dumps(dict(row, canLaunch=False)))
            return int(row['closeBlocked'])
        if action in SHORT:
            record = short_call(database, action, **args)
        else:
            record = hold(database, **args) if action == 'hold' else operate(database, action, **args)
        if action in ('status', 'list'):
            record['mo2Downloads'] = mo2_downloads.current()
        if json_listing:
            record.update(database=str(database), viewerOpen=_locked(viewer))
    except KeyboardInterrupt:
        return 0 if action == 'watch' else 130
    except (ValueError, OSError, sqlite3.Error) as error:
        if action in SHORT or action == 'downloads':
            print(json.dumps(dict(status='error', canLaunch=False, error=str(error))))
        else:
            print(str(error), file=sys.stderr)
        return 2
    print(_display(record['notices'], record['mo2Downloads']) if action == 'list' and not json_listing else
          json.dumps(record, ensure_ascii=True))
    return 0
