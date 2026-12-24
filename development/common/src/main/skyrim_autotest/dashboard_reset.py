"""Clear an existing launch board after explicit operator authorization."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from . import dashboard


def reset(database):
    with (
        dashboard.exclusive_session(),
        closing(dashboard._connect(database, create=False)) as connection,
        connection,
    ):
        connection.execute('BEGIN IMMEDIATE')
        if dashboard._locked(dashboard._lock_path(connection)):
            raise ValueError('An active Dashboard owner still holds the stand')
        closed_ids = [
            row['id'] for row in connection.execute('SELECT id FROM notices WHERE closed = 0 ORDER BY sequence')
        ]
        connection.execute('UPDATE notices SET closed = 1 WHERE closed = 0')
    return {'schemaVersion': 1, 'closedRequestIds': closed_ids}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True, help='Path to the existing Autotest board')
    parser.add_argument('--confirm', action='store_true', required=True,
                        help='Confirm closure of all open requests on this board')
    args = parser.parse_args(argv)
    try:
        result = reset(args.db)
    except (ValueError, OSError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
