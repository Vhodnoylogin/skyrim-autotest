"""Exercise the owned VR marker transfer with native-shaped replies."""

import copy
import unittest
from unittest.mock import patch

from skyrim_autotest import bootstrap, hardware, native, runner


RECIPE = "qasmoke-marker-moveto-v1"
SOURCE = {"editorId": "RealmLorkhan", "formId": "0x0601A5C6"}
DESTINATION = {"editorId": "QASmoke", "formId": "0x00032AE7"}
PLAYER = "0x00000014"
MARKER = "0x0302A1B9"
MENUS = {"openMenus": [], "menuStates": [], "messageBoxOpen": False}
MARKER_ORIGIN = [-2633.919189453125, 1521.9630126953125, 6976.0]
ARRIVAL = [-2749.999755859375, 1535.9998779296875, 6976.447265625]


def function(name, parameters, returns):
    return {"name": name, "params": [{"type": parameter} for parameter in parameters],
            "returnType": returns, "native": True}


DESCRIPTIONS = {
    "Game": {"name": "Game", "globalFunctions": [function("GetFormFromFile", ["int", "string"], "form")]},
    "ObjectReference": {"name": "ObjectReference", "memberFunctions": [
        function("MoveTo", ["objectreference", "float", "float", "float", "bool"], "none"),
    ]},
}


class VRMarkerSession:
    def __init__(self):
        game = {"pid": 17, "birth": 3, "path": r"C:\Games\SkyrimVR.exe"}
        self.scenario = {"kind": "vr-mobility-probe", "cell": SOURCE["editorId"],
                         "startMode": "new-game", "physicalGrab": True}
        self.state = {
            "id": "20261204-120000-marker",
            "configuration": {"game_edition": "vr", "vr_grip_fixture_transition": RECIPE,
                              "reuse_test_profile": False},
            "scenario": self.scenario, "gameEdition": "vr", "game": game, "port": 17000,
            "owned": [{"role": "game", "identity": dict(game)}],
            "testProfile": r"C:\MO2\profiles\Autotest-marker",
            "testProfileName": "Autotest-marker",
            "probeObjectLive": False, "ownedWorldGeneration": 1,
            "driverBackend": "file", "inputBackend": "driver", "hardwareFrame": hardware.neutral(),
            "gameplayBootstrap": {"completed": True, "scene": self.scene(SOURCE), "menus": MENUS},
            "initialWorldTransition": {"completed": True, "mode": "new-game", "worldGeneration": 1,
                                       "afterGame": game, "scene": self.scene(SOURCE),
                                       "menus": MENUS, "events": [], "cursor": 10},
        }
        self.events = []
        self.observed_frame = hardware.neutral()
        for hand in ("left", "right"):
            self.observed_frame[hand]["valid"] = True
        self.marker_base = "0x0000003B"
        self.marker_plugin = "Dragonborn.esm"
        self.arrival_provider_epoch = 1
        self.arrival_event = {"seq": 11, "topic": "scene.cellLoaded", "frame": 1577,
                              "data": {"cell": "QASmoke", "formID": 207591, "interior": True}}
        self.move_reply = {"called": True, "returned": None, "returnedType": "none"}
        self.move_requests = []
        self.arrival_samples = []
        self.sample_id = 0
        self.saved = {}
        self.saved_at_dispatch = None

    def save(self):
        self.saved = copy.deepcopy(self.state)

    def log(self, *_args, **_fields):
        pass

    def phase(self, *_args, **_kwargs):
        pass

    def validate_probe_reference(self, timeout):
        return []

    @staticmethod
    def scene(cell):
        return {"cell": dict(cell), "playerLoaded": True,
                "position": ARRIVAL if cell == DESTINATION else [5578.0, -17423.0, 4506.0]}

    def events_request(self, port, route, **_kwargs):
        if port != self.state["port"] or not route.startswith("api/events?since="):
            raise AssertionError(f"Unexpected lifecycle request: {port} {route}")
        since = int(route.split("=")[1])
        return {"headSeq": max([since, 10] + [event["seq"] for event in self.events]),
                "events": [event for event in self.events if event["seq"] > since]}

    def anchor_sample(self, refs):
        self.sample_id += 1
        rows = []
        for form in refs:
            if form == MARKER:
                identity = {"form": form, "runtimeHandle": 1096085, "loadGeneration": 1,
                            "sourcePlugin": self.marker_plugin, "localFormId": "0x0002A1B9"}
                rows.append({"identity": identity, "status": "available",
                             "baseForm": self.marker_base, "cellForm": DESTINATION["formId"],
                             "position": MARKER_ORIGIN, "loaded3D": False,
                             "deleted": False, "disabled": False})
            elif form == PLAYER:
                arrived = bool(self.move_requests)
                epoch = self.arrival_provider_epoch if arrived else 1
                scene = self.scene(DESTINATION if arrived else SOURCE)
                identity = {"form": form, "runtimeHandle": 1048576, "loadGeneration": epoch}
                rows.append({"identity": identity, "status": "available",
                             "baseForm": "0x00000007", "cellForm": scene["cell"]["formId"],
                             "position": scene["position"], "loaded3D": True,
                             "deleted": False, "disabled": False})
                if arrived:
                    self.arrival_samples.append(self.sample_id)
            else:
                raise AssertionError(f"Unexpected observer form: {form}")
        return {"ok": True, "sessionId": "game-17-observer", "loadGeneration": rows[0]["identity"]["loadGeneration"],
                "sampleId": self.sample_id, "producerMonotonicNs": self.sample_id * 225_000_000,
                "quality": "complete", "phase": "skse_main_thread_task", "space": "world",
                "units": "skyrim_engine_units", "refs": rows}

    def tool(self, tool, args, **_kwargs):
        if tool == "input" and args == {"device": "vrTrackedSet", "action": "observe"}:
            return {"frame": copy.deepcopy(self.observed_frame)}
        if tool == "menu" and args.get("action") == "list":
            return copy.deepcopy(MENUS)
        if tool == "inspect" and args.get("kind") == "scene":
            return self.scene(DESTINATION if self.move_requests else SOURCE)
        if tool == "inspect" and args.get("kind") == "world_observer":
            return self.anchor_sample(args["refs"])
        if tool == "papyrus" and args.get("action") == "describe":
            return copy.deepcopy(DESCRIPTIONS[args["script"]])
        if tool == "papyrus" and args.get("action") == "call":
            script = args["script"]
            method = args["function"]
            if script == "Game" and method == "GetFormFromFile":
                if args.get("args") != [0x02A1B9, "Dragonborn.esm"]:
                    raise AssertionError(f"Unexpected marker selector: {args}")
                return {"called": True, "returned": {"formId": MARKER, "formType": "61"},
                        "returnedType": "Form"}
            if script == "ObjectReference" and method == "MoveTo":
                self.saved_at_dispatch = self.saved.get("probeFixtureTransition", {}).get("nativeMarker")
                self.move_requests.append(copy.deepcopy(args))
                if self.arrival_event is not None:
                    self.events.append(copy.deepcopy(self.arrival_event))
                if isinstance(self.move_reply, BaseException):
                    raise self.move_reply
                return dict(self.move_reply)
        raise AssertionError(f"Unexpected tool dispatch: {tool} {args}")


class VRGripMarkerTransferTests(unittest.TestCase):
    def setUp(self):
        self.session = VRMarkerSession()
        self.enterContext(patch.object(native, "alive", return_value=True))
        self.enterContext(patch.object(native, "identity", return_value=self.session.state["game"]))
        self.enterContext(patch.object(runner.transport, "request", side_effect=lambda *a, **k: self.session.events_request(*a, **k)))
        self.enterContext(patch.object(bootstrap, "wait_gameplay_ready", side_effect=self.ready))

    @staticmethod
    def ready(session, _cell, _new_game, deadline=None, lifecycle_poll=None):
        if lifecycle_poll is not None:
            lifecycle_poll()
        return session.scene(DESTINATION if session.move_requests else SOURCE), copy.deepcopy(MENUS)

    def transfer(self):
        session = self.session
        return bootstrap.prepare_vr_grip_cell(session, session.scenario)

    def test_one_native_call_advances_world_from_fresh_event_and_loaded_samples(self):
        session = self.session
        self.assertEqual(self.transfer(), "QASmoke")
        self.assertEqual(len(session.move_requests), 1)
        move, = session.move_requests
        self.assertEqual(move["self"], {"form": PLAYER})
        marker, x, y, z, match_rotation = move["args"]
        self.assertEqual(marker, {"form": MARKER})
        self.assertAlmostEqual(x, -116.080810546875, places=4)
        self.assertAlmostEqual(y, 14.0369873046875, places=4)
        self.assertEqual(z, 0.0)
        self.assertIs(match_rotation, False)
        self.assertEqual(session.saved_at_dispatch["status"], "intent")
        self.assertTrue(session.saved_at_dispatch["dispatchAttempted"])
        self.assertFalse(session.saved_at_dispatch["dispatchReturned"])
        transition = session.state["probeFixtureTransition"]
        receipt = transition["nativeMarker"]
        self.assertEqual(receipt["status"], "verified")
        self.assertEqual([sample["sampleId"] for sample in receipt["samples"]], session.arrival_samples)
        self.assertEqual(len(session.arrival_samples), 2)
        self.assertLess(receipt["sourceSampleId"], session.arrival_samples[0])
        self.assertLess(*session.arrival_samples)
        self.assertTrue(transition["completed"])
        self.assertEqual(transition["worldGeneration"], 2)
        self.assertEqual(transition["scene"]["cell"], DESTINATION)
        self.assertEqual(transition["cursorBefore"], 10)
        self.assertIn(session.arrival_event, transition["events"])
        self.assertEqual(session.state["initialWorldTransition"]["worldGeneration"], 1)
        with self.assertRaises(ValueError):
            self.transfer()
        self.assertEqual(len(session.move_requests), 1)

    def test_probe_reference_must_be_retired_before_the_move(self):
        self.session.state["probeObjectLive"] = True
        with self.assertRaises(ValueError):
            self.transfer()
        self.assertEqual(self.session.move_requests, [])

    def test_wrong_marker_base_or_plugin_refuses_dispatch(self):
        for field, value in (("marker_base", "0x0000003C"), ("marker_plugin", "Other.esm")):
            with self.subTest(field=field):
                self.session = VRMarkerSession()
                setattr(self.session, field, value)
                with self.assertRaisesRegex(ValueError, "native plugin, base, cell, position or epoch"):
                    self.transfer()
                self.assertEqual(self.session.move_requests, [])

    def test_active_staged_or_native_input_refuses_dispatch(self):
        for frame_source in ("staged", "native"):
            with self.subTest(frame_source=frame_source):
                self.session = VRMarkerSession()
                frame = (self.session.observed_frame if frame_source == "native"
                         else self.session.state["hardwareFrame"])
                frame["right"]["controller"]["pressed"] = 1
                with self.assertRaisesRegex(ValueError, "requires neutral owned and observed"):
                    self.transfer()
                self.assertEqual(self.session.move_requests, [])

    def test_stale_matching_event_cannot_complete_the_transition(self):
        self.session.arrival_event = {**self.session.arrival_event, "seq": 10}
        with self.assertRaisesRegex(ValueError, r"(?i)event|destination|lifecycle"):
            self.transfer()
        self.assertEqual(len(self.session.move_requests), 1)
        self.assertFalse(self.session.state["probeFixtureTransition"]["completed"])
        self.assertEqual(self.session.state["ownedWorldGeneration"], 1)

    def test_fresh_event_with_wrong_numeric_cell_cannot_complete_the_transition(self):
        self.session.arrival_event["data"]["formID"] += 1
        with self.assertRaisesRegex(ValueError, r"(?i)event|destination|identity"):
            self.transfer()
        self.assertEqual(len(self.session.move_requests), 1)
        self.assertFalse(self.session.state["probeFixtureTransition"]["completed"])

    def test_foreign_observer_epoch_after_move_cannot_complete_the_transition(self):
        self.session.arrival_provider_epoch = 2
        with self.assertRaisesRegex(ValueError, "fresh matching loaded Player arrival sample"):
            self.transfer()
        self.assertEqual(len(self.session.move_requests), 1)
        self.assertFalse(self.session.state["probeFixtureTransition"]["completed"])

    def test_lost_move_ack_preserves_intent_and_never_replays(self):
        self.session.move_reply = ConnectionError("MoveTo callback was lost")
        with self.assertRaisesRegex((ConnectionError, ValueError), r"(?i)MoveTo|callback"):
            self.transfer()
        self.assertFalse(self.session.state["probeFixtureTransition"]["completed"])
        self.assertTrue(self.session.saved_at_dispatch["dispatchAttempted"])
        marker = self.session.state["probeFixtureTransition"]["nativeMarker"]
        self.assertEqual(marker["status"], "uncertain")
        self.assertFalse(marker["dispatchReturned"])
        with self.assertRaises(ValueError):
            self.transfer()
        self.assertEqual(len(self.session.move_requests), 1)


if __name__ == "__main__":
    unittest.main()
