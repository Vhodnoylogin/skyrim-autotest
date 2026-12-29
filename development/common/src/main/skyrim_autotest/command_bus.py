"""Durable, vendor-neutral command channel. This module never executes actions.

The inbox and outbox use short SQLite transactions, independent of consumers.
Delivery is explicitly acknowledged; an ambiguous delivery is never auto-retried.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time
import uuid


class BusError(ValueError):
    """A safe, public error without credentials or database internals."""

    def __init__(self, message, code="invalid", status=400):
        super().__init__(message)
        self.code, self.status = code, status


def routed_action_kind(action):
    """Validate the structured action before it can occupy the source link."""
    required = {'schemaVersion', 'operation', 'tool', 'args', 'timeoutSeconds'}
    if (type(action) is not dict or set(action) != required or type(action['schemaVersion']) is not int
            or action['schemaVersion'] != 1 or action['operation'] != 'tool'
            or type(action['args']) is not dict or type(action['timeoutSeconds']) not in (int, float)
            or action['timeoutSeconds'] <= 0):
        raise BusError('A routed action requires an explicit bounded schemaVersion 1 tool request')
    args, timeout = action['args'], action['timeoutSeconds']
    if action['tool'] == 'inspect' and args == {'kind': 'scene'} and timeout <= 30:
        return 'inspect-scene'
    from . import owner_scene

    if timeout <= owner_scene.TIMEOUT:
        if action['tool'] == 'platform' and args == owner_scene.HANDOFF_ARGS:
            return 'owner-handoff'
        if action['tool'] == 'capture' and args == owner_scene.CAPTURE_ARGS:
            return 'capture-original-png'
    if (action['tool'] == 'platform' and set(args) == {'operation', 'request'}
            and args['operation'] == 'input.perform' and type(args['request']) is dict):
        from .component_selection import HAS_SE, HAS_VR
        request = args['request']
        if HAS_VR and request.get('domain') == 'vr-gameplay':
            from . import vr_motion
            try:
                vr_motion.validate_request(request)
            except ValueError as error:
                raise BusError(str(error)) from error
            if request['durationSeconds'] + vr_motion.STEP_OVERHEAD <= timeout <= vr_motion.MAX_TIMEOUT:
                return 'vr-move-hold'
            raise BusError('Routed VR movement timeout must reserve 16 seconds beyond sampling and be at most 32 seconds')
        if HAS_SE and request.get('domain') == 'se-gameplay' and 'actionId' not in request:
            from . import se_motion
            from .se_gameplay import validate
            if request.get('action') != se_motion.ACTION:
                raise BusError('Only movement holds can be routed as SE input')
            try:
                validate('input.perform', dict(request, actionId='routed-validation'))
            except (TypeError, ValueError) as error:
                raise BusError(str(error)) from error
            if request['durationSeconds'] + se_motion.STEP_OVERHEAD <= timeout <= se_motion.MAX_SECONDS + se_motion.STEP_OVERHEAD:
                return 'se-move-hold'
            raise BusError('Routed SE movement timeout must reserve 18 seconds beyond the hold and be at most 68 seconds')
    raise BusError('A routed action must be one bounded scene, move-hold, owner handoff or original PNG request')


class _ExpiredClaim(BusError):
    """Commit only the fail-closed uncertainty transition before returning 409."""


APPLICATION_ID = 0x53414342  # SACB: Skyrim Autotest Command Bus.
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_EXPECTED_UNSET = object()


def external_path(value, name):
    """Refuse repository/runtime aliases before resolving or creating any path."""
    if not isinstance(value, (str, Path)) or not Path(value).is_absolute():
        raise BusError(f"{name} must be an absolute external path")
    supplied = Path(value)
    for candidate in (supplied, *supplied.parents):
        try:
            info = candidate.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, UnicodeError) as exc:
            raise BusError(f"Cannot inspect {name} path") from exc
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise BusError(f"{name} must not use symlinks or reparse-point ancestors")
    resolved = supplied.resolve()
    if resolved.is_relative_to(PACKAGE_ROOT):
        raise BusError(f"{name} must stay outside the source checkout or distribution")
    for parent in (resolved.parent, *resolved.parent.parents):
        try:
            (parent / ".git").lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except (OSError, UnicodeError) as exc:
            raise BusError(f"Cannot inspect {name} repository ancestry") from exc
        raise BusError(f"{name} must stay outside Git repositories")
    return resolved


def _channel_paths(config_path, data):
    config_path = external_path(config_path, "configuration")
    database = external_path(data["database"], "database")
    token = external_path(data["tokenFile"], "tokenFile")
    sidecars = {external_path(str(database) + suffix, "database sidecar") for suffix in ("-wal", "-shm", "-journal")}
    if token == database or config_path in {database, token} or token in sidecars or config_path in sidecars:
        raise BusError("Configuration, database, tokenFile and database sidecars must be distinct")
    return config_path


def _conflict(message):
    return BusError(message, "conflict", 409)


def _identifier(value, name):
    if not isinstance(value, str) or not 1 <= len(value) <= 200:
        raise BusError(f"{name} must be a nonempty string of at most 200 characters")
    if value != value.strip() or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise BusError(f"{name} contains whitespace or control characters")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise BusError(f"{name} must be valid Unicode") from exc
    return value


def _text(value, name="text", limit=32768):
    if not isinstance(value, str) or not value.strip():
        raise BusError(f"{name} must be nonempty text")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as exc:
        raise BusError(f"{name} must be valid Unicode") from exc
    if len(encoded) > limit or any(ord(c) < 32 and c not in "\r\n\t" for c in value):
        raise BusError(f"{name} exceeds its size limit or contains control characters")
    return value


def _validate_json(value, *, depth_limit=8, nested_document=None):
    """Check JSON types; external artifact values need not fit an inline event."""
    def check(item, depth=0):
        if item is nested_document and type(item) is dict:
            depth = 0
        if depth_limit is not None and depth > depth_limit:
            raise BusError("JSON nesting exceeds eight levels")
        if item is None or isinstance(item, (str, bool, int)):
            return
        if isinstance(item, float) and math.isfinite(item):
            return
        if isinstance(item, list):
            for child in item:
                check(child, depth + 1)
            return
        if isinstance(item, dict) and all(isinstance(k, str) for k in item):
            for child in item.values():
                check(child, depth + 1)
            return
        raise BusError("Only finite JSON values are supported")
    try:
        check(value)
    except RecursionError as exc:
        raise BusError("Invalid JSON value") from exc


def _json(value, limit=16384, *, nested_document=None):
    _validate_json(value, nested_document=nested_document)
    try:
        result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(result.encode("utf-8")) > limit:
            raise BusError("JSON value exceeds its size limit")
        return result
    except (UnicodeError, ValueError) as exc:
        raise BusError("Invalid JSON value") from exc


def binding_value(binding):
    if not isinstance(binding, dict) or set(binding) != {"provider", "conversationId", "agentId"}:
        raise BusError("binding requires exactly provider, conversationId and agentId")
    return {key: _identifier(binding[key], key) for key in sorted(binding)}


def action_ingress(value):
    if type(value) is not dict or set(value) != {'binding', 'textSourceId', 'voiceSourceId'}:
        raise BusError('agentInput requires binding and distinct text/voice source IDs')
    binding = binding_value(value['binding'])
    text = _identifier(value['textSourceId'], 'textSourceId')
    voice = _identifier(value['voiceSourceId'], 'voiceSourceId')
    if len({text, voice, 'operator.actions'}) != 3:
        raise BusError('Agent input source IDs must be distinct from each other and the executor')
    return {'binding': binding, 'textSourceId': text, 'voiceSourceId': voice}


def _recorded_input(row):
    content = {'sessionId': row['session_id'], 'sourceId': row['source_id'], 'sourceEventId': row['source_event_id'],
               'kind': row['kind'], 'text': row['text'], 'priority': row['priority'], 'metadata': json.loads(row['metadata'])}
    pinned = {**content, 'expectedBinding': json.loads(row['binding'])}
    return any(hashlib.sha256(_json(item, 65536).encode('utf-8')).hexdigest() == row['digest']
               for item in (content, pinned))


def _output_digest(session, channel, event, text, command):
    content = {'sessionId': session, 'channel': channel, 'sourceEventId': event, 'text': text, 'commandId': command}
    return hashlib.sha256(_json(content, 65536).encode('utf-8')).hexdigest()


def _action_reply_receipt(row, result=None):
    value = result if result is not None else json.loads(row['result']) if row['result'] else None
    if (type(value) is dict and set(value) == {'outboxId', 'commandId', 'binding', 'receiptRef'}
            and value['outboxId'] == row['id'] and value['commandId'] == row['command_id']
            and value['binding'] == json.loads(row['binding'])):
        try:
            _identifier(value['receiptRef'], 'output provider receipt reference')
        except BusError:
            return None
        return value
    return None


def strict_json(data, *, document_root=None):
    from .storage import json_checks
    try:
        value = json.loads(data, **json_checks("Duplicate JSON keys are forbidden",
                                              "Nonfinite JSON values are forbidden", BusError))
        _json(value, limit=131072, nested_document=document_root(value) if document_root else None)
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, BusError):
            raise
        raise BusError("Malformed JSON") from exc


def _channel_identity(database, con):
    row = con.execute("SELECT value FROM channel_metadata WHERE key='channelId'").fetchone()
    if row is None or not isinstance(row["value"], str) or not re.fullmatch(r"[0-9a-f]{32}", row["value"]):
        raise BusError("Command channel identity is invalid")
    location = os.path.normcase(str(database.resolve()))
    return {"schemaVersion": 1, "channelId": row["value"],
            "databaseLocationSha256": hashlib.sha256(location.encode('utf-8')).hexdigest()}


def read_interactive_route(database, channel, input_session, action_session, agent, action_binding):
    """Read only the exact bound pair in one SQLite snapshot."""
    path = external_path(database, 'database')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as con:
        con.row_factory = sqlite3.Row
        con.execute('BEGIN')
        version = con.execute('PRAGMA user_version').fetchone()[0]
        application = con.execute('PRAGMA application_id').fetchone()[0]
        if (version, application) != (1, APPLICATION_ID) or _channel_identity(path, con) != channel:
            raise BusError('The original command channel changed before attachment')
        route = con.execute('''SELECT r.*, player.binding AS player_binding, executor.binding AS executor_binding
                               FROM interactive_routes r
                               JOIN sessions player ON player.id=r.input_session
                               JOIN sessions executor ON executor.id=r.action_session
                               WHERE r.input_session=? AND r.action_session=?''',
                            (input_session, action_session)).fetchone()
        if (route is None or route['player_binding'] != _json(binding_value(agent['binding']))
                or route['executor_binding'] != _json(binding_value(action_binding))
                or route['text_source'] != agent['textSourceId'] or route['voice_source'] != agent['voiceSourceId']):
            raise BusError('The original paired interactive route or binding changed')
        expires = route['expires']
        if type(expires) not in (int, float) or not math.isfinite(expires) or expires <= time.time():
            raise BusError('The paired interactive route is closed or expired')
        permissions = con.execute('SELECT action_kind FROM interactive_action_permissions WHERE action_session=?',
                                  (action_session,)).fetchall()
        return expires, {'inspect-scene', *(entry['action_kind'] for entry in permissions)}


class _Delivery:
    """Claim transitions shared by addressed commands and consumer-owned output."""

    def __init__(self, bus, *, outbound):
        self.bus = bus
        self.outbound = outbound
        self.table, self.kind = ("outbox", "outbox") if outbound else ("commands", "command")
        self.key, self.view = ("item", bus._outgoing) if outbound else ("command", bus._command)
        self.id_key = self.kind + "Id"

    def row(self, con, session, key):
        row = con.execute(f"SELECT * FROM {self.table} WHERE id=? AND session_id=?", (key, session)).fetchone()
        if row is None:
            label = "Outbox item" if self.outbound else "Command"
            raise BusError(f"{label} does not exist in this session", "not_found", 404)
        return row

    def mark_expired(self, con, session, key, reason="claim_expired; delivery must be reconciled explicitly"):
        con.execute(f"UPDATE {self.table} SET state='uncertain' WHERE id=?", (key,))
        self.bus._event(con, session, self.kind + ".uncertain",
                        {"id": key, "reason": reason})

    def expire(self, con, session, channel=None):
        where = "session_id=? AND state IN ('claimed','delivered') AND claim_until<=?"
        args = [session, self.bus.clock()]
        if channel is not None:
            where += " AND channel=?"
            args.append(channel)
        for row in con.execute(f"SELECT id FROM {self.table} WHERE {where}", args).fetchall():
            self.mark_expired(con, session, row["id"])

    def claimed(self, con, session, key, claim, owner):
        self.bus._session(con, session, None if self.outbound else owner)
        _identifier(key, self.id_key)
        _identifier(claim, "claimId")
        if self.outbound:
            _identifier(owner, "consumerId")
        row = self.row(con, session, key)
        matches = row["consumer_id"] == owner if self.outbound else row["binding"] == _json(binding_value(owner))
        if row["claim_id"] != claim or not matches:
            raise _conflict(self.kind.capitalize() + " claim does not match")
        if row["state"] in ("claimed", "delivered") and row["claim_until"] <= self.bus.clock():
            self.mark_expired(con, session, key)
            # _transaction commits this transition even though the operation is refused.
            raise _ExpiredClaim(f"Expired {self.kind} claim is uncertain and requires reconciliation", "conflict", 409)
        return row

    def _record(self, con, session, key, owner, state, **extra):
        fields = {self.id_key: key, **extra}
        if self.outbound:
            fields["consumerId"] = owner
        self.bus._event(con, session, self.kind + "." + state, fields)
        return {self.key: self.view(self.row(con, session, key)), "duplicate": False}

    def delivered(self, session, key, claim, owner):
        with self.bus._transaction() as con:
            row = self.claimed(con, session, key, claim, owner)
            if row["state"] == "delivered":
                return {self.key: self.view(row), "duplicate": True}
            if row["state"] != "claimed":
                raise _conflict("Only a currently claimed item can be marked delivered")
            con.execute(f"UPDATE {self.table} SET state='delivered' WHERE id=?", (key,))
            return self._record(con, session, key, owner, "delivered")

    def renew(self, session, key, claim, owner):
        with self.bus._transaction() as con:
            row = self.claimed(con, session, key, claim, owner)
            if row["state"] not in ("claimed", "delivered"):
                raise _conflict("Only an active claim can be renewed")
            now = self.bus.clock()
            if row["claim_until"] <= now:
                self.mark_expired(con, session, key)
                raise _ExpiredClaim("Expired claim is uncertain and requires explicit reconciliation", "conflict", 409)
            until = now + self.bus.claim_timeout
            con.execute(f"UPDATE {self.table} SET claim_until=? WHERE id=?", (until, key))
            return {self.id_key: key, "claimUntil": until}

    def complete(self, session, key, claim, owner, result, observed_channel=None):
        value = _json({} if result is None else result)
        with self.bus._transaction() as con:
            row = self.claimed(con, session, key, claim, owner)
            if row["state"] == "completed":
                if row["result"] != value:
                    raise _conflict("Completion was already recorded with another result")
                return {self.key: self.view(row), "duplicate": True}
            if row["state"] != "delivered":
                raise _conflict("Record delivery before completion; reconcile uncertain delivery explicitly")
            result = json.loads(value)
            if self.outbound:
                if row['source_event_id'].startswith(('action-reply.', 'dialogue-reply.')) and _action_reply_receipt(row, result) is None:
                    raise BusError('Linked reply completion needs the exact output provider receipt and original binding')
            elif observed_channel is not None:
                self.bus._routed_source(con, row, observed_channel)
                con.execute('UPDATE interactive_links SET observed=1 WHERE action_id=?', (key,))
            return self.finish(con, session, key, owner, result)

    def finish(self, con, session, key, owner, result):
        con.execute(f"UPDATE {self.table} SET state='completed',result=? WHERE id=?", (_json(result), key))
        return self._record(con, session, key, owner, "completed", result=result)

    def reconcile(self, session, key, disposition, note, *, binding=None, result=None, claim=None, consumer=None):
        _text(note, "note", 4096)
        if disposition not in ("uncertain", "not_delivered", "completed", "abandoned"):
            raise BusError("disposition must be uncertain, not_delivered, completed or abandoned")
        value = _json({} if result is None else result)
        with self.bus._transaction() as con:
            if self.outbound and (claim is not None or consumer is not None):
                if claim is None or consumer is None or disposition != "uncertain":
                    raise BusError("An outbox consumer can only report uncertainty on its exact claim")
                row = self.claimed(con, session, key, claim, consumer)
            else:
                self.bus._session(con, session, binding)
                row = self.row(con, session, key)
            if disposition == "uncertain":
                if row["state"] not in ("claimed", "delivered", "uncertain"):
                    raise _conflict("Only an active delivery can become uncertain")
                state = "uncertain"
            else:
                if row["state"] != "uncertain":
                    raise _conflict(f"Only an uncertain {self.kind} can be reconciled")
                pending = "pending" if self.outbound else "received"
                state = pending if disposition == "not_delivered" else "completed"
            if self.outbound:
                receipt = _json({"reconciled": disposition, "note": note}) if state == "completed" else None
                con.execute("UPDATE outbox SET state=?,claim_id=NULL,consumer_id=NULL,claim_until=NULL,result=? WHERE id=?",
                            (state, receipt, key))
            else:
                if disposition == "abandoned":
                    value = _json({"outcome": "abandoned", "note": note})
                con.execute("UPDATE commands SET state=?,result=?,claim_id=?,claim_until=? WHERE id=?",
                            (state, value if state == "completed" else None,
                             None if state == "received" else row["claim_id"],
                             None if state == "received" else row["claim_until"], key))
            self.bus._event(con, session, self.kind + ".reconciled",
                            {self.id_key: key, "disposition": disposition, "note": note})
            return {self.key: self.view(self.row(con, session, key))}


class CommandBus:
    """One external SQLite database; connections are never shared across threads."""

    def __init__(self, database, claim_timeout=300, clock=time.time, *, initialize=True):
        self.database = external_path(database, "database")
        if isinstance(claim_timeout, bool) or not isinstance(claim_timeout, (int, float)) or not 5 <= claim_timeout <= 3600:
            raise BusError("claim timeout must be between 5 and 3600 seconds")
        self.claim_timeout, self.clock = claim_timeout, clock
        self._inbound = _Delivery(self, outbound=False)
        self._outbound = _Delivery(self, outbound=True)
        self.existing = not initialize
        if self.existing:
            with closing(self._connect()) as con:
                version = con.execute("PRAGMA user_version").fetchone()[0]
                application = con.execute("PRAGMA application_id").fetchone()[0]
                if (version, application) != (1, APPLICATION_ID):
                    raise BusError("Refusing a foreign or unsupported command database")
                self._identity(con)
            return
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as con:
            version = con.execute("PRAGMA user_version").fetchone()[0]
            application = con.execute("PRAGMA application_id").fetchone()[0]
            populated = con.execute("SELECT 1 FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' LIMIT 1").fetchone()
            if (version, application) != (1, APPLICATION_ID) and (version != 0 or application != 0 or populated):
                raise BusError("Refusing a foreign or unsupported command database")
            schema = """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, binding TEXT, created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS commands (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL REFERENCES sessions(id), binding TEXT NOT NULL,
                    source_id TEXT NOT NULL, source_event_id TEXT NOT NULL, digest TEXT NOT NULL,
                    kind TEXT NOT NULL, text TEXT NOT NULL, priority TEXT NOT NULL,
                    metadata TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
                    claim_id TEXT, claim_until REAL, result TEXT,
                    UNIQUE(source_id, source_event_id)
                );
                CREATE INDEX IF NOT EXISTS command_session_order ON commands(session_id, seq);
                CREATE TABLE IF NOT EXISTS outbox (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                    session_id TEXT NOT NULL REFERENCES sessions(id), binding TEXT NOT NULL, command_id TEXT,
                    channel TEXT NOT NULL, source_event_id TEXT NOT NULL, digest TEXT NOT NULL,
                    text TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
                    claim_id TEXT, consumer_id TEXT, claim_until REAL, result TEXT,
                    UNIQUE(session_id, channel, source_event_id)
                );
                CREATE INDEX IF NOT EXISTS outbox_session_order ON outbox(session_id, channel, seq);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    type TEXT NOT NULL, created REAL NOT NULL, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_session_order ON events(session_id, id);
                CREATE TABLE IF NOT EXISTS channel_metadata (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS interactive_routes (
                    input_session TEXT PRIMARY KEY REFERENCES sessions(id),
                    action_session TEXT UNIQUE NOT NULL REFERENCES sessions(id),
                    text_source TEXT NOT NULL, voice_source TEXT NOT NULL, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS interactive_se_move_routes (
                    action_session TEXT PRIMARY KEY REFERENCES interactive_routes(action_session)
                );
                CREATE TABLE IF NOT EXISTS interactive_action_permissions (
                    action_session TEXT NOT NULL REFERENCES interactive_routes(action_session),
                    action_kind TEXT NOT NULL, PRIMARY KEY (action_session, action_kind)
                );
                INSERT OR IGNORE INTO interactive_action_permissions(action_session,action_kind)
                    SELECT action_session,'se-move-hold' FROM interactive_se_move_routes;
                CREATE TABLE IF NOT EXISTS interactive_links (
                    input_id TEXT PRIMARY KEY REFERENCES commands(id),
                    action_id TEXT UNIQUE NOT NULL REFERENCES commands(id),
                    input_claim TEXT NOT NULL, observed INTEGER NOT NULL DEFAULT 0
                );
                PRAGMA user_version=1;
            """
            for statement in schema.split(";"):
                if statement.strip():
                    con.execute(statement)
            con.execute(f"PRAGMA application_id={APPLICATION_ID}")
            con.execute("INSERT OR IGNORE INTO channel_metadata(key,value) VALUES ('channelId',?)", (uuid.uuid4().hex,))
            self._identity(con)
        # Set persistent journal mode only after proving that this is our database.
        with closing(self._connect()) as con:
            con.execute("PRAGMA journal_mode=WAL")

    def _connect(self):
        location = self.database.as_uri() + '?mode=rw' if self.existing else str(self.database)
        con = sqlite3.connect(location, timeout=5, isolation_level=None, uri=self.existing)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA synchronous=FULL")
        con.execute("PRAGMA busy_timeout=5000")
        return con

    @contextmanager
    def _transaction(self):
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.commit()
        except _ExpiredClaim:
            con.commit()
            raise
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def _event(self, con, session, event_type, data):
        cursor = con.execute("INSERT INTO events(session_id,type,created,data) VALUES(?,?,?,?)",
                             (session, event_type, self.clock(), _json(data, 65536)))
        return cursor.lastrowid

    def _session(self, con, session_id, binding=None):
        _identifier(session_id, "sessionId")
        row = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise BusError("Session does not exist", "not_found", 404)
        if binding is not None:
            expected = _json(binding_value(binding))
            if row["binding"] != expected:
                raise BusError("Agent binding does not match this session", "binding_mismatch", 403)
        return row

    @staticmethod
    def _command(row, include_claim=False):
        if row is None:
            return None
        result = {"id": row["id"], "sequence": row["seq"], "sessionId": row["session_id"],
                  "binding": json.loads(row["binding"]), "sourceId": row["source_id"],
                  "sourceEventId": row["source_event_id"], "digest": row["digest"],
                  "kind": row["kind"], "text": row["text"], "priority": row["priority"],
                  "metadata": json.loads(row["metadata"]), "state": row["state"], "createdAt": row["created"],
                  "result": json.loads(row["result"]) if row["result"] else None}
        if include_claim:
            result.update(claimId=row["claim_id"], claimUntil=row["claim_until"])
        return result

    @staticmethod
    def _outgoing(row, include_claim=False):
        result = {"id": row["id"], "sequence": row["seq"], "sessionId": row["session_id"],
                  "binding": json.loads(row["binding"]),
                  "commandId": row["command_id"], "channel": row["channel"],
                  "sourceEventId": row["source_event_id"], "digest": row["digest"], "text": row["text"],
                  "state": row["state"], "createdAt": row["created"],
                  "result": json.loads(row["result"]) if row["result"] else None}
        if include_claim:
            result.update(claimId=row["claim_id"], claimUntil=row["claim_until"], consumerId=row["consumer_id"])
        return result

    def create_session(self, sessionId):
        _identifier(sessionId, "sessionId")
        with self._transaction() as con:
            if con.execute("SELECT id FROM sessions WHERE id=?", (sessionId,)).fetchone() is None:
                con.execute("INSERT INTO sessions VALUES(?,NULL,?)", (sessionId, self.clock()))
                self._event(con, sessionId, "session.created", {})
        return {"sessionId": sessionId}

    def bind(self, sessionId, binding):
        value = _json(binding_value(binding))
        with self._transaction() as con:
            row = self._session(con, sessionId)
            if row["binding"] == value:
                return {"sessionId": sessionId, "binding": json.loads(value), "duplicate": True}
            if con.execute("SELECT 1 FROM interactive_routes WHERE input_session=? OR action_session=?",
                           (sessionId, sessionId)).fetchone():
                raise _conflict('Cannot change the binding of an owned interactive route')
            if con.execute("SELECT id FROM commands WHERE session_id=? AND state!='completed' LIMIT 1", (sessionId,)).fetchone():
                raise _conflict("Cannot change binding while commands are unfinished")
            if con.execute("SELECT id FROM outbox WHERE session_id=? AND state!='completed' LIMIT 1", (sessionId,)).fetchone():
                raise _conflict("Cannot change binding while outbound delivery is unfinished")
            con.execute("UPDATE sessions SET binding=? WHERE id=?", (value, sessionId))
            self._event(con, sessionId, "session.bound", {"binding": json.loads(value)})
        return {"sessionId": sessionId, "binding": json.loads(value), "duplicate": False}

    def submit(self, sessionId, sourceId, sourceEventId, kind, text, priority="normal", metadata=None,
               expectedBinding=_EXPECTED_UNSET, *, expectedChannel=None):
        _identifier(sourceId, "sourceId")
        _identifier(sourceEventId, "sourceEventId")
        _text(text)
        if kind not in ("text", "asr.final"):
            raise BusError("kind must be text or asr.final; provisional ASR is forbidden")
        if priority not in ("normal", "stop", "cancel"):
            raise BusError("priority must be normal, stop or cancel")
        metadata = {} if metadata is None else metadata
        if not isinstance(metadata, dict):
            raise BusError("metadata must be an object")
        metadata_json = _json(metadata)
        content = {"sessionId": sessionId, "sourceId": sourceId, "sourceEventId": sourceEventId,
                   "kind": kind, "text": text, "priority": priority, "metadata": metadata}
        expected_json = None
        if expectedBinding is not _EXPECTED_UNSET:
            content["expectedBinding"] = binding_value(expectedBinding)
            expected_json = _json(content["expectedBinding"])
        digest = hashlib.sha256(_json(content, 65536).encode("utf-8")).hexdigest()
        with self._transaction() as con:
            if expectedChannel is not None and self._identity(con) != expectedChannel:
                raise _conflict("Command channel changed before ingress")
            session = self._session(con, sessionId)
            old = con.execute("SELECT * FROM commands WHERE source_id=? AND source_event_id=?", (sourceId, sourceEventId)).fetchone()
            if old:
                if old["digest"] != digest:
                    raise _conflict("Source event id was already used with different immutable content")
                if expected_json is not None and old["binding"] != expected_json:
                    raise _conflict("Original command target does not match expectedBinding")
                return {"command": self._command(old), "duplicate": True, "acknowledged": True}
            if session["binding"] is None:
                raise _conflict("Bind a specific agent before accepting commands")
            if expected_json is not None and session["binding"] != expected_json:
                raise _conflict("Session binding changed before ingress; expectedBinding does not match")
            route = con.execute("SELECT expires FROM interactive_routes WHERE input_session=?", (sessionId,)).fetchone()
            if route is not None and (route["expires"] == 0 or route["expires"] <= self.clock()):
                raise _conflict("Player input route is closed or expired; no new command was accepted")
            row = self._insert_command(con, session, sourceId, sourceEventId, digest, kind, text, priority, metadata_json)
            result = {"command": self._command(row), "duplicate": False, "acknowledged": True}
        return result

    def _insert_command(self, con, session, source, event, digest, kind, text, priority, metadata):
        item_id = uuid.uuid4().hex
        con.execute("""INSERT INTO commands(id,session_id,binding,source_id,source_event_id,digest,
                       kind,text,priority,metadata,state,created) VALUES(?,?,?,?,?,?,?,?,?,?,'received',?)""",
                    (item_id, session['id'], session['binding'], source, event, digest,
                     kind, text, priority, metadata, self.clock()))
        self._event(con, session['id'], 'command.received', {'commandId': item_id, 'sourceId': source,
                    'sourceEventId': event, 'digest': digest, 'priority': priority})
        return con.execute('SELECT * FROM commands WHERE id=?', (item_id,)).fetchone()

    def open_interactive_route(self, input_session, action_session, action_binding, admission, maximum_seconds,
                               *, allow_se_move_hold=False, allow_vr_move_hold=False,
                               owner_actions=()):
        """Create both bindings together. Existing pairs are never reopened or rebound."""
        policy = action_ingress(admission)
        target = binding_value(action_binding)
        if (type(allow_se_move_hold) is not bool or type(allow_vr_move_hold) is not bool
                or (allow_se_move_hold and allow_vr_move_hold)):
            raise BusError('Interactive movement admission must select at most one edition')
        if owner_actions not in ((), ('owner-handoff',), ('owner-handoff', 'capture-original-png')):
            raise BusError('Original PNG permission requires an admitted owner handoff')
        if (_identifier(input_session, 'input session') == _identifier(action_session, 'action session')
                or policy['binding'] == target or type(maximum_seconds) is not int or not 1 <= maximum_seconds <= 14400):
            raise BusError('Distinct interactive input and executor sessions require a bounded lifetime')
        with self._transaction() as con:
            if con.execute('SELECT 1 FROM sessions WHERE id IN (?,?)', (input_session, action_session)).fetchone():
                raise _conflict('An interactive command session already exists')
            now = self.clock()
            for session_id, bound in ((input_session, policy['binding']), (action_session, target)):
                con.execute('INSERT INTO sessions VALUES(?,?,?)', (session_id, _json(bound), now))
                self._event(con, session_id, 'session.created', {})
                self._event(con, session_id, 'session.bound', {'binding': bound})
            con.execute('INSERT INTO interactive_routes VALUES(?,?,?,?,?)',
                        (input_session, action_session, policy['textSourceId'], policy['voiceSourceId'], now + maximum_seconds))
            if allow_se_move_hold or allow_vr_move_hold:
                movement = 'se-move-hold' if allow_se_move_hold else 'vr-move-hold'
                con.execute('INSERT INTO interactive_action_permissions VALUES(?,?)', (action_session, movement))
            con.executemany('INSERT INTO interactive_action_permissions VALUES(?,?)',
                            ((action_session, kind) for kind in owner_actions))

    def close_interactive_route(self, action_session, action_binding, channel):
        with self._transaction() as con:
            if self._identity(con) != channel:
                raise _conflict('Interactive channel changed')
            self._session(con, action_session, action_binding)
            route = con.execute('SELECT * FROM interactive_routes WHERE action_session=?', (action_session,)).fetchone()
            if route is None:
                raise _conflict('Interactive route is unavailable')
            con.execute('UPDATE interactive_routes SET expires=0 WHERE action_session=?', (action_session,))
            rows = con.execute('''SELECT l.input_id,l.action_id,l.observed,a.state FROM interactive_links l
                                 JOIN commands a ON a.id=l.action_id WHERE a.session_id=?
                                 ORDER BY a.seq LIMIT 257''', (action_session,)).fetchall()
            return {'inputSessionId': route['input_session'], 'actionSessionId': action_session,
                    'complete': len(rows) <= 256,
                    'actions': [{'commandId': row['input_id'], 'actionId': row['action_id'], 'state': row['state'],
                                 'observed': bool(row['observed']), 'replies': self._action_replies(
                                     con, route['input_session'], row['input_id'], row['action_id'])}
                                for row in rows[:256]]}

    def route_action(self, sessionId, commandId, claimId, binding, action):
        kind = routed_action_kind(action)
        encoded = _json(action)
        with self._transaction() as con:
            origin = self._inbound.claimed(con, sessionId, commandId, claimId, binding)
            route = con.execute('SELECT * FROM interactive_routes WHERE input_session=?', (sessionId,)).fetchone()
            if route is None or not _recorded_input(origin):
                raise _conflict('This input has no owned route or its immutable record changed')
            if kind != 'inspect-scene' and con.execute(
                    'SELECT 1 FROM interactive_action_permissions WHERE action_session=? AND action_kind=?',
                    (route['action_session'], kind)).fetchone() is None:
                raise _conflict('This action is not admitted for this interactive route')
            link = self._linked(con, commandId)
            if link is not None:
                if link['input_claim'] != claimId or link['text'] != encoded:
                    raise _conflict('This input already has a different routed action or claim')
                return {'actionId': link['action_id'], 'sessionId': route['action_session'], 'duplicate': True}
            source = route['text_source'] if origin['kind'] == 'text' else route['voice_source']
            if (origin['state'] != 'delivered' or route['expires'] <= self.clock()
                    or origin['kind'] not in ('text', 'asr.final') or origin['source_id'] != source):
                raise _conflict('An active delivered text or final ASR claim from the admitted source is required')
            target = self._session(con, route['action_session'])
            event = 'agent-action.' + commandId
            if con.execute('SELECT 1 FROM commands WHERE source_id=? AND source_event_id=?',
                           ('operator.actions', event)).fetchone():
                raise _conflict('The action event is already reserved without a source link')
            digest = hashlib.sha256(_json({'inputDigest': origin['digest'], 'sessionId': target['id'],
                                          'action': action}).encode('utf-8')).hexdigest()
            row = self._insert_command(con, target, 'operator.actions', event, digest, 'text', encoded, 'normal', '{}')
            con.execute('INSERT INTO interactive_links(input_id,action_id,input_claim) VALUES(?,?,?)',
                        (commandId, row['id'], claimId))
            self._event(con, sessionId, 'interaction.action-queued', {'commandId': commandId, 'actionId': row['id']})
            return {'actionId': row['id'], 'sessionId': target['id'], 'duplicate': False}

    @staticmethod
    def _linked(con, command_id):
        return con.execute('''SELECT l.*, a.session_id,a.text,a.state,a.result FROM interactive_links l
                             JOIN commands a ON a.id=l.action_id WHERE l.input_id=?''', (command_id,)).fetchone()

    def _routed_source(self, con, command, channel):
        if self._identity(con) != channel:
            raise _conflict('Interactive channel changed')
        link = con.execute('SELECT * FROM interactive_links WHERE action_id=?', (command['id'],)).fetchone()
        route = con.execute('SELECT * FROM interactive_routes WHERE action_session=?', (command['session_id'],)).fetchone()
        if link is None or route is None or route['expires'] <= self.clock():
            raise _conflict('The action has no active owned input route')
        session = self._session(con, route['input_session'])
        source = self._inbound.claimed(con, session['id'], link['input_id'], link['input_claim'], json.loads(session['binding']))
        expected = hashlib.sha256(_json({'inputDigest': source['digest'], 'sessionId': command['session_id'],
                                         'action': strict_json(command['text'])}).encode('utf-8')).hexdigest()
        if source['state'] != 'delivered' or not _recorded_input(source) or command['digest'] != expected:
            raise _conflict('The routed action lost its original input, action bytes or active claim')
        provenance = {'sessionId': session['id'], 'commandId': source['id'], 'sourceId': source['source_id'],
                      'sourceEventId': source['source_event_id'], 'kind': source['kind'], 'digest': source['digest']}
        return provenance, min(route['expires'], source['claim_until'])

    def owner_input_sequence(self, session_id, binding, channel, command_id=None):
        """Read the player input order, independent of when the model routes an action."""
        with self._transaction() as con:
            if self._identity(con) != channel:
                raise _conflict('Interactive channel changed during owner return')
            self._session(con, session_id, binding)
            if command_id is None:
                return con.execute('SELECT coalesce(max(seq),0) FROM commands WHERE session_id=?',
                                   (session_id,)).fetchone()[0]
            row = con.execute('SELECT seq FROM commands WHERE session_id=? AND id=?',
                              (session_id, command_id)).fetchone()
            if row is None:
                raise _conflict('Owner return requires an original input on this session')
            return row[0]

    def routed_source(self, session_id, action_id, claim_id, binding, channel):
        with self._transaction() as con:
            command = self._inbound.claimed(con, session_id, action_id, claim_id, binding)
            return self._routed_source(con, command, channel)

    def action_status(self, sessionId, commandId, binding):
        with closing(self._connect()) as con:
            self._session(con, sessionId, binding)
            source = con.execute('SELECT id FROM commands WHERE id=? AND session_id=? AND binding=?',
                                 (commandId, sessionId, _json(binding_value(binding)))).fetchone()
            link = self._linked(con, commandId) if source else None
            if link is None:
                raise BusError('No routed action for this exact input command', 'not_found', 404)
            return {'actionId': link['action_id'], 'sessionId': link['session_id'], 'state': link['state'],
                    'observed': bool(link['observed']), 'result': json.loads(link['result']) if link['result'] else None,
                    'replies': self._action_replies(con, sessionId, commandId, link['action_id'])}

    @staticmethod
    def _action_replies(con, session, command_id, action_id):
        rows = con.execute('''SELECT * FROM outbox WHERE session_id=? AND command_id=? AND source_event_id=?
                              ORDER BY seq''', (session, command_id, 'action-reply.' + action_id)).fetchall()
        return [{'outboxId': row['id'], 'channel': row['channel'], 'state': row['state'],
                 'receipt': _action_reply_receipt(row) if row['state'] == 'completed' else None} for row in rows]

    def reply_action(self, sessionId, commandId, claimId, binding, channel, text):
        if channel not in ('response', 'speech'):
            raise BusError('Linked reply channel must be response or speech')
        with self._transaction() as con:
            source = self._inbound.claimed(con, sessionId, commandId, claimId, binding)
            link = self._linked(con, commandId)
            if (source['state'] not in ('delivered', 'completed') or not _recorded_input(source)
                    or link is None or link['input_claim'] != claimId
                    or link['state'] != 'completed' or not link['observed']):
                raise _conflict('A linked reply requires a completed owned observation for this input claim')
            return self._enqueue_outbox(con, sessionId, channel, 'action-reply.' + link['action_id'], text, commandId,
                                        linked=True)

    def reply_turn(self, session, command, claim, binding, expected_channel, text, *, dialogue_only=False):
        """Commit all requested media with the input. A clarification has no action or game evidence."""
        with self._transaction() as con:
            source = self._inbound.claimed(con, session, command, claim, binding)
            route = con.execute('SELECT * FROM interactive_routes WHERE input_session=?', (session,)).fetchone()
            if (self._identity(con) != expected_channel or not route or route['expires'] <= self.clock()
                    or source['state'] not in ('delivered', 'completed') or not _recorded_input(source)
                    or source['source_id'] != {'text': route['text_source'], 'asr.final': route['voice_source']}.get(source['kind'])):
                raise _conflict('An active paired player input and the original claim are required')
            link = self._linked(con, command)
            if dialogue_only:
                if link is not None:
                    raise _conflict('An input routed to the game cannot become a clarification')
                action = None
                event = 'dialogue-reply.' + command
            else:
                if (not link or link['session_id'] != route['action_session'] or link['input_claim'] != claim
                        or link['state'] != 'completed' or not link['observed']):
                    raise _conflict('Wait for the observed game result or send a clarification before routing')
                action = link['action_id']
                event = 'action-reply.' + action
            spoken = json.loads(source['metadata']).get('speechReply') is True
            if spoken and (not isinstance(text, str) or not text.isprintable()
                           or text != text.strip() or len(text) > 500):
                raise BusError('A spoken reply requires one line of at most 500 printable characters')
            channels = ('response', 'speech') if spoken else ('response',)
            ids = {ch: self._enqueue_outbox(con, session, ch, event, text, command, linked=True)['item']['id']
                   for ch in channels}
            result = {'actionId': action, 'outbox': ids}
            duplicate = source['state'] == 'completed'
            if duplicate:
                if source['result'] != _json(result):
                    raise _conflict('Input already completed by a different consumer')
            else:
                self._inbound.finish(con, session, command, binding, result)
            return {'status': 'queued', 'commandId': command, 'duplicate': duplicate, **result}

    def next(self, sessionId, binding, *, reviewOf=None):
        # Internal executor review lane. It never reconciles or reclaims an
        # uncertain row. The caller must admit only reads/finish while held.
        if reviewOf is not None:
            if (type(reviewOf) is not list or not reviewOf or len(reviewOf) > 128 or
                    len(set(reviewOf)) != len(reviewOf)):
                raise BusError("reviewOf requires unique prior uncertain command ids")
            for item in reviewOf:
                _identifier(item, "reviewOf commandId")
        with self._transaction() as con:
            session = self._session(con, sessionId, binding)
            self._inbound.expire(con, sessionId)
            if reviewOf is not None:
                rows = con.execute("SELECT * FROM commands WHERE session_id=? ORDER BY seq", (sessionId,)).fetchall()
                for item in reviewOf:
                    prior = next((row for row in rows if row['id'] == item), None)
                    if (prior is None or prior['binding'] != session['binding'] or
                            prior['state'] not in ('uncertain', 'completed')):
                        return {"command": None, "blocked": {"id": item, "state": "review-binding-changed"}}
                row = next((row for row in rows if row['state'] != 'completed' and row['id'] not in reviewOf), None)
            else:
                row = con.execute("SELECT * FROM commands WHERE session_id=? AND state!='completed' ORDER BY seq LIMIT 1", (sessionId,)).fetchone()
            if row is None:
                return {"command": None, "blocked": None}
            if row["state"] != "received":
                return {"command": None, "blocked": {"id": row["id"], "state": row["state"]}}
            if row["binding"] != session["binding"]:
                raise _conflict("Command target does not match the session binding")
            claim = uuid.uuid4().hex
            con.execute("UPDATE commands SET state='claimed',claim_id=?,claim_until=? WHERE id=?",
                        (claim, self.clock() + self.claim_timeout, row["id"]))
            self._event(con, sessionId, "command.claimed", {"commandId": row["id"], "binding": binding_value(binding)})
            if reviewOf is not None:
                self._event(con, sessionId, "command.review-claimed", {"commandId": row['id'], "reviewOf": reviewOf})
            return {"command": self._command(con.execute("SELECT * FROM commands WHERE id=?", (row["id"],)).fetchone(), True), "blocked": None}

    def delivered(self, sessionId, commandId, claimId, binding):
        return self._inbound.delivered(sessionId, commandId, claimId, binding)

    def renew(self, sessionId, commandId, claimId, binding):
        return self._inbound.renew(sessionId, commandId, claimId, binding)

    def complete(self, sessionId, commandId, claimId, binding, result=None, *, observed_channel=None):
        return self._inbound.complete(sessionId, commandId, claimId, binding, result, observed_channel)

    def reconcile(self, sessionId, commandId, binding, disposition, note, result=None):
        return self._inbound.reconcile(sessionId, commandId, disposition, note,
                                       binding=binding_value(binding), result=result)

    def _enqueue_outbox(self, con, sessionId, channel, sourceEventId, text, commandId, *, linked=False):
        _identifier(sourceEventId, "sourceEventId")
        if sourceEventId.startswith(('action-reply.', 'dialogue-reply.')) and not linked:
            raise BusError('Use reply-action for reserved linked replies')
        _text(text)
        digest = _output_digest(sessionId, channel, sourceEventId, text, commandId)
        row = con.execute("SELECT * FROM outbox WHERE session_id=? AND channel=? AND source_event_id=?",
                          (sessionId, channel, sourceEventId)).fetchone()
        if row:
            if row["digest"] != digest:
                raise _conflict("Outbox event id was already used with different immutable content")
            return {"item": self._outgoing(row), "duplicate": True}
        item_id = uuid.uuid4().hex
        binding = self._session(con, sessionId)["binding"]
        con.execute("""INSERT INTO outbox(id,session_id,binding,command_id,channel,source_event_id,digest,text,state,created)
                       VALUES(?,?,?,?,?,?,?,?,'pending',?)""", (item_id, sessionId, binding, commandId, channel, sourceEventId, digest, text, self.clock()))
        self._event(con, sessionId, "speech.requested" if channel == "speech" else "response.created",
                    {"outboxId": item_id, "commandId": commandId, "binding": json.loads(binding), "text": text, "digest": digest})
        return {"item": self._outgoing(con.execute("SELECT * FROM outbox WHERE id=?", (item_id,)).fetchone()), "duplicate": False}

    def respond(self, sessionId, commandId, claimId, binding, sourceEventId, text):
        with self._transaction() as con:
            row = self._inbound.claimed(con, sessionId, commandId, claimId, binding)
            if row["state"] not in ("delivered", "completed"):
                raise _conflict("Responses require a delivered command")
            return self._enqueue_outbox(con, sessionId, "response", sourceEventId, text, commandId)

    def speech(self, sessionId, binding, sourceEventId, text, commandId=None):
        with self._transaction() as con:
            self._session(con, sessionId, binding)
            if commandId is not None and not con.execute("SELECT id FROM commands WHERE id=? AND session_id=?", (commandId, sessionId)).fetchone():
                raise BusError("Command does not exist in this session", "not_found", 404)
            return self._enqueue_outbox(con, sessionId, "speech", sourceEventId, text, commandId)

    def outbox_next(self, sessionId, channel, consumerId, *, linkedBinding=None):
        _identifier(consumerId, "consumerId")
        if channel not in ("speech", "response"):
            raise BusError("channel must be speech or response")
        with self._transaction() as con:
            self._session(con, sessionId, linkedBinding)
            self._outbound.expire(con, sessionId, channel)
            row = con.execute("SELECT * FROM outbox WHERE session_id=? AND channel=? AND state!='completed' ORDER BY seq LIMIT 1", (sessionId, channel)).fetchone()
            if row is None:
                return {"item": None, "blocked": None}
            if row["state"] != "pending":
                return {"item": None, "blocked": {"id": row["id"], "state": row["state"]}}
            if linkedBinding is not None:
                link = self._linked(con, row['command_id'])
                if (link is None or row['source_event_id'] != 'action-reply.' + link['action_id']
                        or link['state'] != 'completed' or link['observed'] != 1):
                    return {"item": None, "blocked": {"id": row["id"], "state": "not-linked-observed"}}
            return self._claim_output(con, row, consumerId)

    def _claim_output(self, con, row, consumer):
        if row['digest'] != _output_digest(row['session_id'], row['channel'], row['source_event_id'],
                                          row['text'], row['command_id']):
            raise _conflict('The queued reply changed before delivery')
        claim = uuid.uuid4().hex
        con.execute("UPDATE outbox SET state='claimed',claim_id=?,consumer_id=?,claim_until=? WHERE id=?",
                    (claim, consumer, self.clock() + self.claim_timeout, row["id"]))
        self._event(con, row['session_id'], "outbox.claimed",
                    {"outboxId": row["id"], "channel": row['channel'], "consumerId": consumer})
        observed = con.execute("SELECT * FROM outbox WHERE id=?", (row["id"],)).fetchone()
        return {"item": self._outgoing(observed, True), "blocked": None}

    def claim_linked_response(self, sessionId, commandId, binding, consumerId, expectedChannel,
                              *, channel='response', dialogue=False):
        """Claim just the selected reply. Clarifications require explicit dialogue handling."""
        if channel not in ('response', 'speech'):
            raise BusError('Unknown player reply channel')
        _identifier(commandId, 'commandId')
        _identifier(consumerId, 'consumerId')
        with self._transaction() as con:
            if self._identity(con) != expectedChannel:
                raise _conflict('The original command channel changed before response delivery')
            session = self._session(con, sessionId, binding)
            route = con.execute('SELECT * FROM interactive_routes WHERE input_session=?', (sessionId,)).fetchone()
            if route is None or route['expires'] <= self.clock():
                raise _conflict('The original paired route is closed or expired')
            source = con.execute('SELECT * FROM commands WHERE id=? AND session_id=? AND binding=?',
                                 (commandId, sessionId, session['binding'])).fetchone()
            if source is None or not _recorded_input(source):
                raise BusError('The exact owner input command could not be found', 'not_found', 404)
            link = self._linked(con, commandId)
            if link is None and dialogue and source['state'] == 'completed':
                event = 'dialogue-reply.' + commandId
            elif link is None or link['state'] != 'completed' or link['observed'] != 1:
                return {'item': None, 'blocked': None}
            elif link['session_id'] != route['action_session']:
                raise _conflict('Linked response belongs to a different paired action session')
            else:
                event = 'action-reply.' + link['action_id']
            row = con.execute('''SELECT * FROM outbox WHERE session_id=? AND channel=?
                                 AND command_id=? AND binding=? AND source_event_id=?''',
                              (sessionId, channel, commandId, session['binding'], event)).fetchone()
            if row is None:
                return {'item': None, 'blocked': None}
            if dialogue:
                result = json.loads(source['result'] or '{}')
                if (source['state'] != 'completed' or type(result) is not dict
                        or result.get('actionId') != (link['action_id'] if link else None)
                        or type(result.get('outbox')) is not dict or result['outbox'].get(channel) != row['id']):
                    raise _conflict('Reply does not match the completed dialogue turn')
            if row['state'] == 'completed':
                receipt = _action_reply_receipt(row)
                if receipt is not None:
                    return {'item': None, 'blocked': None, 'receipt': receipt}
                return {'item': None, 'blocked': {'id': row['id'], 'state': 'receipt-unavailable'}}
            if row['state'] == 'pending':
                return self._claim_output(con, row, consumerId)
            if row['state'] in ('claimed', 'delivered') and row['claim_until'] <= self.clock():
                self._outbound.mark_expired(con, sessionId, row['id'], 'claim_expired')
                return {'item': None, 'blocked': {'id': row['id'], 'state': 'uncertain'}}
            return {'item': None, 'blocked': {'id': row['id'], 'state': row['state']}}

    def outbox_complete(self, sessionId, outboxId, claimId, consumerId, result=None):
        return self._outbound.complete(sessionId, outboxId, claimId, consumerId, result)

    def outbox_delivered(self, sessionId, outboxId, claimId, consumerId):
        return self._outbound.delivered(sessionId, outboxId, claimId, consumerId)

    def outbox_renew(self, sessionId, outboxId, claimId, consumerId):
        return self._outbound.renew(sessionId, outboxId, claimId, consumerId)

    def outbox_reconcile(self, sessionId, outboxId, disposition, note, *, claimId=None, consumerId=None):
        return self._outbound.reconcile(sessionId, outboxId, disposition, note, claim=claimId, consumer=consumerId)

    def action_result(self, session_id, binding, channel, command_id):
        """Poll an existing machine command without resubmitting or claiming it."""
        with closing(self._connect()) as con:
            if self._identity(con) != channel:
                raise _conflict('Command channel changed during observation')
            self._session(con, session_id, binding)
            row = con.execute('SELECT * FROM commands WHERE id=? AND session_id=? AND binding=?',
                              (command_id, session_id, _json(binding_value(binding)))).fetchone()
            if not row or row['source_id'] != 'operator.actions' or not _recorded_input(row):
                raise BusError('Unknown command for this game session')
            return self._command(row)

    def events(self, sessionId, afterId=0, limit=100):
        if type(afterId) is not int or afterId < 0 or type(limit) is not int or not 1 <= limit <= 500:
            raise BusError("afterId must be a nonnegative integer and limit an integer in 1..500")
        with closing(self._connect()) as con:
            self._session(con, sessionId)
            rows = con.execute("SELECT * FROM events WHERE session_id=? AND id>? ORDER BY id LIMIT ?", (sessionId, afterId, limit)).fetchall()
            return {"events": [{"id": r["id"], "sessionId": r["session_id"], "type": r["type"], "createdAt": r["created"],
                                "data": json.loads(r["data"])} for r in rows],
                    "nextAfterId": rows[-1]["id"] if rows else afterId}

    def _identity(self, con):
        return _channel_identity(self.database, con)

    def identity(self):
        """Read the durable channel identity without changing session/queue state."""
        with closing(self._connect()) as con:
            return self._identity(con)

    def status(self, sessionId=None):
        with closing(self._connect()) as con:
            if sessionId is None:
                return {"schemaVersion": 1, "sessions": [{"sessionId": r["id"], "binding": json.loads(r["binding"]) if r["binding"] else None}
                        for r in con.execute("SELECT * FROM sessions ORDER BY created,id")]}
            session = self._session(con, sessionId)
            return {"sessionId": sessionId, "binding": json.loads(session["binding"]) if session["binding"] else None,
                    "commands": {r["state"]: r["n"] for r in con.execute("SELECT state,count(*) n FROM commands WHERE session_id=? GROUP BY state", (sessionId,))},
                    "outbox": [{"channel": r["channel"], "state": r["state"], "count": r["n"]} for r in con.execute("SELECT channel,state,count(*) n FROM outbox WHERE session_id=? GROUP BY channel,state", (sessionId,))]}


# One strict dispatch contract shared by HTTP, CLI JSON calls and the stdio bridge.
OPERATIONS = {
    "identity": ("identity", (), ()),
    "sessions": ("create_session", ("sessionId",), ()),
    "bind": ("bind", ("sessionId", "binding"), ()),
    "submit": ("submit", ("sessionId", "sourceId", "sourceEventId", "kind", "text"),
               ("priority", "metadata", "expectedBinding", "expectedChannel")),
    "route-action": ("route_action", ("sessionId", "commandId", "claimId", "binding", "action"), ()),
    "action-status": ("action_status", ("sessionId", "commandId", "binding"), ()),
    "reply-action": ("reply_action", ("sessionId", "commandId", "claimId", "binding", "channel", "text"), ()),
    "next": ("next", ("sessionId", "binding"), ()),
    "delivered": ("delivered", ("sessionId", "commandId", "claimId", "binding"), ()),
    "renew": ("renew", ("sessionId", "commandId", "claimId", "binding"), ()),
    "complete": ("complete", ("sessionId", "commandId", "claimId", "binding"), ("result",)),
    "reconcile": ("reconcile", ("sessionId", "commandId", "binding", "disposition", "note"), ("result",)),
    "respond": ("respond", ("sessionId", "commandId", "claimId", "binding", "sourceEventId", "text"), ()),
    "speech": ("speech", ("sessionId", "binding", "sourceEventId", "text"), ("commandId",)),
    "outbox-next": ("outbox_next", ("sessionId", "channel", "consumerId"), ()),
    "outbox-delivered": ("outbox_delivered", ("sessionId", "outboxId", "claimId", "consumerId"), ()),
    "outbox-renew": ("outbox_renew", ("sessionId", "outboxId", "claimId", "consumerId"), ()),
    "outbox-complete": ("outbox_complete", ("sessionId", "outboxId", "claimId", "consumerId"), ("result",)),
    "outbox-reconcile": ("outbox_reconcile", ("sessionId", "outboxId", "disposition", "note"), ()),
    "events": ("events", ("sessionId",), ("afterId", "limit")),
    "status": ("status", (), ("sessionId",)),
}


def dispatch(bus, operation, arguments):
    if operation not in OPERATIONS:
        raise BusError("Unknown operation", "not_found", 404)
    method, required, optional = OPERATIONS[operation]
    if not isinstance(arguments, dict) or not set(required) <= set(arguments) or set(arguments) - set(required) - set(optional):
        raise BusError("Operation arguments have missing or unknown fields")
    try:
        return getattr(bus, method)(**arguments)
    except (TypeError, OverflowError, sqlite3.InterfaceError, sqlite3.ProgrammingError) as exc:
        raise BusError("Operation argument type is invalid") from exc


def load_config(path):
    path = external_path(path, "configuration")
    try:
        data = strict_json(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise BusError("Cannot read command channel configuration") from exc
    allowed = {"schemaVersion", "database", "tokenFile", "host", "port", "maxRequestBytes", "claimTimeoutSeconds"}
    if not isinstance(data, dict) or set(data) - allowed or not {"schemaVersion", "database", "tokenFile"} <= set(data):
        raise BusError("Invalid command channel configuration fields")
    if type(data["schemaVersion"]) is not int or data["schemaVersion"] != 1:
        raise BusError("Unsupported command channel configuration version")
    for key in ("database", "tokenFile"):
        if not isinstance(data[key], str):
            raise BusError(f"{key} must be an absolute external path")
    _channel_paths(path, data)
    if data.get("host", "127.0.0.1") != "127.0.0.1":
        raise BusError("Only the literal loopback host 127.0.0.1 is supported")
    for key, default, lower, upper in (("port", 8767, 1, 65535), ("maxRequestBytes", 65536, 1024, 131072),
                                       ("claimTimeoutSeconds", 300, 5, 3600)):
        value = data.get(key, default)
        if type(value) is not int or not lower <= value <= upper:
            raise BusError(f"Invalid {key}")
        data[key] = value
    data["host"] = "127.0.0.1"
    return data


def read_token(config):
    try:
        with open(config["tokenFile"], "rb") as stream:
            raw = stream.read(513)
        token = raw.decode("ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise BusError("Cannot read command channel token file") from exc
    if len(raw) > 512 or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token):
        raise BusError("Token must contain 32..256 ASCII URL-safe characters")
    return token


def initialize(config_path, session_id=None):
    config_path = external_path(config_path, "configuration")
    if not config_path.exists():
        data = {"schemaVersion": 1, "database": str(config_path.parent / "commands.sqlite3"),
                "tokenFile": str(config_path.parent / "command-channel.token"), "host": "127.0.0.1", "port": 8767,
                "maxRequestBytes": 65536, "claimTimeoutSeconds": 300}
        _channel_paths(config_path, data)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        with config_path.open("x", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
    config = load_config(config_path)
    token_path = Path(config["tokenFile"])
    token_path.parent.mkdir(parents=True, exist_ok=True)
    if not token_path.exists():
        fd = os.open(str(token_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    read_token(config)
    bus = CommandBus(config["database"], config["claimTimeoutSeconds"])
    if session_id:
        bus.create_session(session_id)
    return {"config": str(config_path), "sessionId": session_id, "status": bus.status(session_id)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Durable text/final-ASR channel; never executes game actions")
    parser.add_argument("--config", required=True, help="External command-channel.json")
    sub = parser.add_subparsers(dest="operation", required=True)
    init = sub.add_parser("init")
    init.add_argument("--session")
    serve = sub.add_parser("serve")
    serve.add_argument("--ready-file", help="Optional external startup receipt, containing no token")
    sub.add_parser("mcp", help="Serve the minimal stdio MCP bridge")
    for operation in OPERATIONS:
        command = sub.add_parser(operation)
        command.add_argument("--json", default="{}", help="Exact operation JSON object; never put a token here")
        command.add_argument("--json-file", help="Read arguments from an external UTF-8 file")
    args = parser.parse_args(argv)
    try:
        if args.operation == "init":
            result = initialize(args.config, args.session)
        elif args.operation == "serve":
            from .command_bus_http import serve
            serve(args.config, args.ready_file)
            return 0
        elif args.operation == "mcp":
            from .command_bus_mcp import serve_stdio
            serve_stdio(args.config)
            return 0
        else:
            config = load_config(args.config)
            raw = Path(args.json_file).read_text(encoding="utf-8") if args.json_file else args.json
            result = dispatch(CommandBus(config["database"], config["claimTimeoutSeconds"]), args.operation, strict_json(raw))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (BusError, OSError, UnicodeError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc) if isinstance(exc, BusError) else "Command channel storage or startup failure",
                          "code": exc.code if isinstance(exc, BusError) else "unavailable"}), file=__import__("sys").stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
