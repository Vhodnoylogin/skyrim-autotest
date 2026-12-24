"""Guarded native transfer for the owned VR grip fixture."""
import copy
import math
import time

from . import actor_domain, hardware, native, vr_pickup
from .api_contract import validate_description
from .fixture_actors import PLAYER
from .fixture_anchor import CELL, POSITION, TARGET, TARGET_POSITION, TRANSITION_RECIPE
from .interactive_bindings import BindingError, _native_call
from .platform import Backend
from .readiness_state import gameplay_ready

OFFSET = tuple(end - origin for end, origin in zip(POSITION, TARGET_POSITION, strict=True))


def _near(position, expected, tolerance):
    return (isinstance(position, list) and len(position) == 3
            and all(type(axis) in (int, float) and math.isfinite(axis) for axis in position)
            and math.dist(position, expected) <= tolerance)


def _metadata(backend):
    functions = [
        ("Game", "globalFunctions", "GetFormFromFile", ["int", "string"], "form"),
        ("ObjectReference", "memberFunctions", "MoveTo",
         ["objectreference", "float", "float", "float", "bool"], "none"),
    ]
    for script, scope, function, parameters, returns in functions:
        description = backend.call("papyrus", {"action": "describe", "script": script})
        method, = validate_description(script, description, scope, {function: parameters})
        if method["native"] is not True or str(method["returnType"]).casefold() != returns:
            raise BindingError("VR grip marker requires native metadata for " + script + "." + function)


class Transfer:
    """Retain exact custody, one dispatch and an independent arrival bracket."""

    def __init__(self, session, transition, source_scene, deadline):
        self.session = session
        self.transition = transition
        self.source_scene = source_scene
        self.backend = Backend(session, deadline)
        state = session.state
        self.game = copy.deepcopy(state.get("game"))
        self.port = state.get("port")
        self.profile = state.get("testProfile")
        self.run_id = state.get("id")
        self.generation = state.get("ownedWorldGeneration")
        self.source = state.get("initialWorldTransition")
        self.record = None

    def _guard(self):
        state = self.session.state
        transition = self.transition.record
        origin = transition.get("fromWorld", {})
        frame = state.get("hardwareFrame")
        if (state.get("configuration", {}).get("vr_grip_fixture_transition") != TRANSITION_RECIPE
                or state.get("configuration", {}).get("game_edition") != "vr"
                or not isinstance(self.run_id, str) or not self.run_id or state.get("id") != self.run_id
                or not self.game or state.get("game") != self.game or not native.alive(self.game)
                or not any(row.get("role") == "game" and row.get("identity") == self.game
                           for row in state.get("owned", []))
                or type(self.port) is not int or self.port <= 0 or state.get("port") != self.port
                or not self.profile or state.get("testProfile") != self.profile
                or state.get("driverBackend") != "file" or state.get("inputBackend") != "driver"
                or type(self.generation) is not int or self.generation <= 0
                or state.get("ownedWorldGeneration") != self.generation
                or state.get("initialWorldTransition") is not self.source or not self.source
                or self.source.get("completed") is not True or self.source.get("worldInvalidated") is True
                or self.source.get("afterGame") != self.game or self.source.get("worldGeneration") != self.generation
                or state.get("gameplayBootstrap", {}).get("completed") is not True
                or state.get("probeFixtureTransition") is not transition or transition.get("mode") != "cell"
                or transition.get("completed") is not False or transition.get("beforeGame") != self.game
                or origin.get("transitionKey") != "initialWorldTransition"
                or origin.get("worldGeneration") != self.generation
                or state.get("probeObjectLive") or state.get("ownedLoadTransition")
                or state.get("interactiveSession") or state.get("vrControlToken")):
            raise BindingError("VR grip marker lost its exact process, profile or world custody")
        if not frame or hardware.active(frame):
            raise BindingError("VR grip marker requires neutral owned and observed controller input")
        self.backend.remaining()

    def _ready_source(self):
        self._guard()
        scene = self.backend.call("inspect", {"kind": "scene"})
        menus = self.backend.call("menu", {"action": "list", "includeFlags": True})
        frame = self.backend.call("input", {"device": "vrTrackedSet", "action": "observe"}).get("frame")
        expected_cell = self.source_scene.get("cell", {})
        if (not gameplay_ready(scene, menus)
                or scene["cell"].get("editorId") != expected_cell.get("editorId")
                or scene["cell"].get("formId") != expected_cell.get("formId")
                or not isinstance(expected_cell.get("formId"), str) or expected_cell["formId"] == CELL):
            raise BindingError("VR grip marker source changed or is not ready")
        if not vr_pickup.input_matches(frame, hardware.neutral(), "right"):
            raise BindingError("VR grip marker requires neutral owned and observed controller input")
        return expected_cell["formId"]

    def _observe(self, reference):
        identity, row, snapshot = actor_domain.anchor(self.backend, reference)
        if (snapshot.get("phase") != "skse_main_thread_task" or snapshot.get("space") != "world"
                or snapshot.get("units") != "skyrim_engine_units"
                or type(snapshot.get("sampleId")) is not int or snapshot["sampleId"] <= 0
                or type(snapshot.get("producerMonotonicNs")) is not int or snapshot["producerMonotonicNs"] <= 0):
            raise BindingError("VR grip marker requires a typed native world observation")
        return identity, row, snapshot

    def _player(self, cell):
        incarnation, actor, snapshot = self._observe(PLAYER["reference"])
        if (actor.get("baseForm") != PLAYER["base"] or actor.get("cellForm") != cell
                or actor["loaded3D"] is not True):
            raise BindingError("VR grip marker player base, loaded scene or cell differs")
        return incarnation, actor, snapshot

    def _marker(self, target, player):
        identity, marker, _ = self._observe(target)
        form = marker.get("identity", {})
        if (str(form.get("sourcePlugin", "")).casefold() != TARGET["plugin"].casefold()
                or actor_domain.form(form.get("localFormId")) != "0x0002A1B9"
                or marker.get("baseForm") != "0x0000003B" or marker.get("cellForm") != CELL
                or not _near(marker.get("position"), TARGET_POSITION, .01)
                or any(identity[key] != player[key] for key in ("sessionId", "loadGeneration"))):
            raise BindingError("VR grip marker native plugin, base, cell, position or epoch differs")
        return {"reference": target, **TARGET, "incarnation": identity, "position": marker["position"]}

    def dispatch(self):
        transition = self.transition.record
        if "nativeMarker" in transition or "cellRequest" in transition:
            raise BindingError("VR grip marker transfer was already attempted; never replay")
        source_cell = self._ready_source()
        _metadata(self.backend)
        target = actor_domain.form(self.backend.resolve(TARGET))
        if int(target, 16) >> 24 >= 0xFE or int(target, 16) & 0xFFFFFF != int(TARGET["localId"], 16):
            raise BindingError("VR grip marker did not resolve to a full-plugin reference")
        player, _, _ = self._player(source_cell)
        marker = self._marker(target, player)
        self._ready_source()
        fresh_player, _, source = self._player(source_cell)
        if fresh_player != player or self._marker(target, fresh_player) != marker:
            raise BindingError("VR grip marker or player incarnation changed before dispatch")
        self._guard()
        self.transition.read()
        self._guard()
        cursor = transition["cursor"]
        self.record = {
            "route": TRANSITION_RECIPE, "status": "intent", "runId": self.run_id,
            "game": self.game, "worldGenerationBefore": self.generation, "target": marker,
            "offsetGameUnits": list(OFFSET), "playerIncarnation": player, "sourceScene": self.source_scene,
            "sourceSampleId": source["sampleId"], "sourceProducerMonotonicNs": source["producerMonotonicNs"],
            "dispatchAttempted": False, "dispatchReturned": False, "samples": [],
        }
        transition["cellRequest"] = {"cell": "QASmoke", "cursorBefore": cursor}
        transition["nativeMarker"] = self.record
        self.session.save()
        self.session.log("vr-grip-marker-intent", receipt=copy.deepcopy(self.record))
        self._guard()
        self.record["dispatchAttempted"] = True
        self.session.save()
        _native_call(self.backend, {"script": "ObjectReference", "function": "MoveTo", "returnType": "none"},
                     [{"form": target}, *OFFSET, False], PLAYER["reference"])
        self._guard()
        self.record.update(status="returned", dispatchReturned=True)
        self.session.save()
        return cursor

    def confirm(self, scene, menus):
        if (not gameplay_ready(scene, menus, "QASmoke") or scene["cell"].get("formId") != CELL):
            raise BindingError("VR grip marker destination is not the ready QASmoke cell")
        transition = self.transition.record
        cursor = transition["cellRequest"]["cursorBefore"]
        self._guard()
        self.transition.read()
        if not any(row["seq"] > cursor and row["topic"] == "scene.cellLoaded"
                   and row.get("data", {}).get("cell") == "QASmoke"
                   and row["data"].get("formID") == int(CELL, 16)
                   and row["data"].get("interior") is True for row in transition["events"]):
            raise BindingError("VR grip marker lacks the fresh native QASmoke interior event")
        for index in range(2):
            if index:
                self.backend.pause(.21)
            self._guard()
            self.transition.read()
            current = self.backend.call("inspect", {"kind": "scene"})
            current_menus = self.backend.call("menu", {"action": "list", "includeFlags": True})
            if not gameplay_ready(current, current_menus, "QASmoke") or current["cell"].get("formId") != CELL:
                raise BindingError("VR grip marker destination changed during the arrival bracket")
            player, actor, snapshot = self._player(CELL)
            sample_id, tick = snapshot["sampleId"], snapshot["producerMonotonicNs"]
            if (player != self.record["playerIncarnation"] or not _near(actor.get("position"), POSITION, 4)
                    or sample_id <= self.record["sourceSampleId"] or tick <= self.record["sourceProducerMonotonicNs"]):
                raise BindingError("VR grip marker lacks a fresh matching loaded Player arrival sample")
            samples = self.record["samples"]
            if samples and (sample_id <= samples[-1]["sampleId"]
                            or tick - samples[-1]["producerMonotonicNs"] < 200_000_000
                            or not _near(actor["position"], samples[-1]["actor"]["position"], 1)):
                raise BindingError("VR grip marker Player placement did not remain stable")
            samples.append({"sampleId": sample_id, "producerMonotonicNs": tick, "sample": snapshot, "actor": actor})
        self._guard()
        self.transition.read()
        self._guard()
        self.record["status"] = "verified"
        self.session.save()
        self.session.log("vr-grip-marker-verified", receipt=copy.deepcopy(self.record))
        return current, current_menus

    def failed(self, error):
        if self.record is not None:
            attempted = self.record["dispatchAttempted"]
            self.record.update(status="uncertain" if attempted else "refused", reason=str(error))
            self.session.save()
