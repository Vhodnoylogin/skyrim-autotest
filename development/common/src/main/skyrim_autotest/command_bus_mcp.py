"""Minimal newline-delimited stdio MCP transport, with no host-specific hooks.

Only protocol 2024-11-05, initialize/ping and tools/list/tools/call are supported.
Starting this process gives it the local user's database-file authority. The HTTP
bearer token is not sent over stdio. The command channel has no game launcher.
The separate agent_api server uses this transport with its own tool allowlist.
"""
from __future__ import annotations

import json
import sqlite3
import sys

from .command_bus import BusError, CommandBus, OPERATIONS, dispatch, load_config, strict_json


PROTOCOL_VERSION = "2024-11-05"
MAX_LINE_BYTES = 131072
_COMMANDS = {"command_" + op.replace("-", "_"): (op, required, optional)
             for op, (_, required, optional) in OPERATIONS.items()}


def _property(name):
    if name == 'action':
        from . import owner_scene
        from .component_selection import HAS_SE, HAS_VR

        def movement(schema, minimum, maximum, optional=()):
            args = {'type': 'object', 'required': ['operation', 'request'], 'additionalProperties': False,
                    'properties': {'operation': {'const': 'input.perform'},
                                   'request': {'type': 'object', 'properties': schema,
                                               'required': [key for key in schema if key not in optional],
                                               'additionalProperties': False}}}
            return {'properties': {'tool': {'const': 'platform'}, 'args': args,
                                   'timeoutSeconds': {'minimum': minimum, 'maximum': maximum}}}

        moves = []
        if HAS_SE:
            from .se_gameplay import CONTROLS, DOMAIN
            from .se_motion import ACTION, MAX_SECONDS, MIN_SECONDS, MODES, STEP_OVERHEAD

            motion = {'domain': {'const': DOMAIN}, 'action': {'const': ACTION},
                      'direction': {'enum': list(CONTROLS)},
                      'durationSeconds': {'type': 'number', 'minimum': MIN_SECONDS, 'maximum': MAX_SECONDS},
                      'locomotion': {'enum': list(MODES)},
                      'minimumTravelGameUnits': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 1_000_000},
                      'minimumSampledMovementSeconds': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': MAX_SECONDS}}
            moves.append(movement(motion, MIN_SECONDS + STEP_OVERHEAD, MAX_SECONDS + STEP_OVERHEAD,
                                  ('minimumSampledMovementSeconds',)))
        if HAS_VR:
            from . import vr_motion
            vr = {'domain': {'const': vr_motion.DOMAIN}, 'action': {'const': vr_motion.ACTION},
                  'direction': {'const': 'forward'},
                  'durationSeconds': {'type': 'number', 'minimum': vr_motion.MIN_SECONDS, 'maximum': vr_motion.MAX_SECONDS},
                  'minimumTravelGameUnits': {'type': 'number', 'minimum': 10, 'maximum': 1_000_000}}
            moves.append(movement(vr, vr_motion.MIN_SECONDS + vr_motion.STEP_OVERHEAD, vr_motion.MAX_TIMEOUT))

        return {'type': 'object', 'properties': {'schemaVersion': {'const': 1}, 'operation': {'const': 'tool'},
                'tool': {'enum': ['inspect', 'platform', 'capture']}, 'args': {'type': 'object'},
                'timeoutSeconds': {'type': 'number', 'exclusiveMinimum': 0}},
                'required': ['schemaVersion', 'operation', 'tool', 'args', 'timeoutSeconds'],
                'additionalProperties': False, 'oneOf': [
                    {'properties': {'tool': {'const': 'inspect'}, 'args': {'const': {'kind': 'scene'}},
                                    'timeoutSeconds': {'maximum': 30}}},
                    {'properties': {'tool': {'const': 'platform'}, 'args': {'const': owner_scene.HANDOFF_ARGS},
                                    'timeoutSeconds': {'maximum': owner_scene.TIMEOUT}}},
                    {'properties': {'tool': {'const': 'capture'}, 'args': {'const': owner_scene.CAPTURE_ARGS},
                                    'timeoutSeconds': {'maximum': owner_scene.TIMEOUT}}},
                    *moves]}
    if name in ("binding", "expectedBinding"):
        return {"type": "object", "properties": {key: {"type": "string", "minLength": 1, "maxLength": 200}
                for key in ("provider", "conversationId", "agentId")},
                "required": ["provider", "conversationId", "agentId"], "additionalProperties": False}
    if name == "expectedChannel":
        return {"type": "object", "properties": {"schemaVersion": {"const": 1},
                "channelId": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                "databaseLocationSha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}},
                "required": ["schemaVersion", "channelId", "databaseLocationSha256"], "additionalProperties": False}
    if name in ("afterId", "limit"):
        return {"type": "integer", "minimum": 0 if name == "afterId" else 1,
                **({"maximum": 500} if name == "limit" else {})}
    if name == "metadata":
        return {"type": "object"}
    if name == "result":
        return {}
    if name in ("kind", "priority", "channel", "disposition"):
        return {"type": "string", "enum": {"kind": ["text", "asr.final"], "priority": ["normal", "stop", "cancel"],
                "channel": ["response", "speech"], "disposition": ["uncertain", "not_delivered", "completed", "abandoned"]}[name]}
    return {"type": "string", "minLength": 1, "maxLength": 32768 if name == "text" else 4096 if name == "note" else 200}


def tools_list():
    descriptions = {
        "submit": "Durably receive owner text or FINAL ASR, including while the consumer is busy. Never executes it.",
        "next": "Exclusively claim the next command for the exact bound agent. Active or uncertain delivery blocks the queue.",
        "delivered": "Record that the bound host accepted the command BEFORE interpreting or executing any authorized action.",
        "complete": "Record completion and actual result. This is distinct from receipt, delivery and a first response.",
        'route-action': 'Queue one scene observation, admitted movement, owner handoff or original PNG for the active paired input claim.',
        'action-status': 'Read the paired executor result and separate output-provider receipt state.',
        'reply-action': 'Queue a reply on the original input session after a completed owned observation.',
        "respond": "Durably publish a text response in the response outbox; this alone does not display it in a host chat.",
        "speech": "Publish speech.requested for a separately connected sound adapter. Never synthesizes or plays sound.",
        "reconcile": "Explicitly resolve an uncertain delivery from evidence. not_delivered permits retry; never guess it.",
        "outbox-next": "Exclusively claim one response/speech item for an external adapter; never auto-replays uncertain output.",
        "events": "Read durable session events from an external persisted cursor. Reading an event is not action authorization.",
    }
    return [{"name": name,
             "description": descriptions.get(operation, "Command channel " + operation + "; never executes game actions."),
             "inputSchema": {"type": "object", "properties": {field: _property(field) for field in required + optional},
                             "required": list(required), "additionalProperties": False}}
            for name, (operation, required, optional) in _COMMANDS.items()]


class StdioBridge:
    document_root = None
    server_info = {"name": "skyrim-autotest-command-channel", "version": "1.0.0"}

    def __init__(self, bus):
        self.bus = bus
        self.initialized = False

    def tools(self):
        return tools_list()

    def accepts(self, name):
        return name in _COMMANDS

    def call(self, name, arguments):
        return dispatch(self.bus, _COMMANDS[name][0], arguments)

    @staticmethod
    def _error(request_id, code, message):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def handle(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return self._error(None, -32600, "Invalid JSON-RPC request")
        request_id = request.get("id")
        if "id" in request and type(request_id) not in (str, int):
            return self._error(None, -32600, "Request id must be a string or integer")
        # Notifications never mutate the bus, even if named tools/call.
        if "id" not in request:
            return None
        method = request["method"]
        params = request.get("params", {})
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "params must be an object")
        if "_meta" in params:
            if not isinstance(params["_meta"], dict):
                return self._error(request_id, -32602, "_meta must be an object")
            params = {key: value for key, value in params.items() if key != "_meta"}
        if method == "initialize":
            if not isinstance(params.get("protocolVersion"), str) or not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
                return self._error(request_id, -32602, "initialize requires protocolVersion, capabilities and clientInfo")
            self.initialized = True
            result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}},
                      "serverInfo": self.server_info}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return self._error(request_id, -32000, "Initialize the stdio bridge first")
        elif method == "tools/list":
            if params:
                return self._error(request_id, -32602, "Pagination is not supported")
            result = {"tools": self.tools()}
        elif method == "tools/call":
            if set(params) - {"name", "arguments"} or not isinstance(params.get("name"), str):
                return self._error(request_id, -32602, "tools/call requires name and arguments")
            if not self.accepts(params["name"]):
                return self._error(request_id, -32602, "Unknown tool")
            try:
                value = self.call(params["name"], params.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, allow_nan=False)}]}
            except BusError as exc:
                result = {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": str(exc), "code": exc.code})}]}
            except (sqlite3.Error, OSError):
                result = {"isError": True, "content": [{"type": "text", "text": "Command channel storage is unavailable"}]}
        else:
            return self._error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve_streams(bus, incoming, outgoing):
    serve_bridge(StdioBridge(bus), incoming, outgoing)


def serve_bridge(bridge, incoming, outgoing):
    while True:
        line = incoming.readline(MAX_LINE_BYTES + 1)
        if not line:
            return
        if len(line.encode("utf-8")) > MAX_LINE_BYTES:
            response = bridge._error(None, -32600, "Message exceeds size limit; connection closing")
            outgoing.write(json.dumps(response) + "\n")
            outgoing.flush()
            return
        try:
            request = strict_json(line, document_root=bridge.document_root)
            response = bridge.handle(request)
        except (BusError, UnicodeError):
            response = bridge._error(None, -32700, "Parse error")
        if response is not None:
            outgoing.write(json.dumps(response, ensure_ascii=False, allow_nan=False) + "\n")
            outgoing.flush()


def serve_stdio(config_path):
    config = load_config(config_path)
    serve_local(StdioBridge(CommandBus(config["database"], config["claimTimeoutSeconds"])))


def serve_local(bridge):
    # JSON-RPC messages are UTF-8 regardless of the Windows console code page.
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    serve_bridge(bridge, sys.stdin, sys.stdout)


if __name__ == "__main__":
    from .command_bus import main
    raise SystemExit(main())
