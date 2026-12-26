"""Native-shaped local controls for the owned post-grip continuation.

The tests use fake replies and a local monotonic clock. They never start MO2,
Skyrim or SteamVR, and do not read the machine's runtime evidence at execution.
"""
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
from unittest.mock import patch
import unittest

from skyrim_autotest import hardware, native, qualification_vr_continuation, runner, vr_grip_continuation, vr_pickup


CELL = {"editorId":"QASmoke", "formId":"0x00032AE7"}
PLAYER = "0x00000014"
ITEM = "0xFF0009A3"
ITEM_BASE = "0x0006F993"
PLAYER_HANDLE = 1048576
ITEM_HANDLE = 1112575
RECIPE = "qasmoke-marker-moveto-v1"
POSITION = [-2749.999755859375,1535.9998779296875,6976.447265625]
PIN = "60956a5afcab2c17e61956e05b144244b7bcf1158850744e54518fe5d523c1e1"
BLOCKER = "WSActivateRollover"
DRIVER = "204-134408845321829115"
OWNER = "9"*32
NATIVE_EPOCH = 1
CLOCK_SECONDS = .03


def tracked(frame=None):
    result = deepcopy(frame or hardware.neutral())
    for index, role in enumerate(("hmd","left","right")):
        result[role].update({"available":True,"connected":True,"valid":True,
                             "trackingResult":200,"index":index})
        if role != "hmd":
            result[role]["controller"]["packetNumber"] = 31302
    return result


def drawn_near_object():
    result = tracked()
    matrix = result["right"]["matrix"]
    matrix[3], matrix[7], matrix[11] = -.035716167237587526,.3214216609484698,-.4500044890965209
    return result


def scene(cell=CELL):
    return {"cell":dict(cell),"playerLoaded":True,"position":list(POSITION)}


def menus(blocker=None):
    names=["HUD Menu"]
    raw={"openMenus":names,"messageBoxOpen":False,"blockedBy":[],
         "menuObservationContract":"official-menu-blockedBy"}
    if blocker:
        names.append(blocker)
        raw["blockedBy"]=[{"name":blocker, "hint":'menu action=close name="'+blocker+'"'}]
        raw["messageBoxOpen"]=blocker=="MessageBoxMenu"
    return raw


def reference(form, handle, cell, native_epoch, disabled=False):
    return {
        "identity":{"form":form,"runtimeHandle":handle,"loadGeneration":native_epoch},
        "status":"available","baseForm":"0x00000007" if form==PLAYER else ITEM_BASE,
        "cellForm":cell["formId"],"position":list(POSITION),
        "loaded3D":not disabled,"disabled":disabled,"deleted":False,
    }


def observer(sample_id, tick_ns, *, selected=False, bad_target_schema=False,
             player_handle=PLAYER_HANDLE, item_handle=ITEM_HANDLE,
             item_state="released", native_epoch=NATIVE_EPOCH, cell=CELL,
             refs=(PLAYER,ITEM)):
    rows = []
    for ref in refs:
        if ref == PLAYER:
            rows.append(reference(PLAYER,player_handle,cell,native_epoch))
        elif ref == ITEM:
            if item_state=="retired":
                rows.append({"form":ITEM,"status":"unavailable","reason":"Reference not resolved"})
            else:
                rows.append(reference(ITEM,item_handle,cell,native_epoch,item_state=="disabled"))
        else:
            raise AssertionError(f"Unexpected ref query {ref}")
    picking = {role:{"targetStatus":"none","target":None}
               for role in ("headset","left","right")}
    if selected:
        picking["right"]={"targetStatus":"available","target":{
            "form":ITEM,"runtimeHandle":item_handle,"loadGeneration":native_epoch}}
    if bad_target_schema:
        picking["left"]={"targetStatus":"unavailable","target":None}
    return {"ok":True,"schemaVersion":1,"phase":"skse_main_thread_task","space":"world",
            "units":"skyrim_engine_units","quality":"complete","sessionId":"provider-26",
            "observerVersion":"0.2.6","loadGeneration":native_epoch,
            "sampleId":sample_id,"producerMonotonicNs":tick_ns, "refs":rows,
            "vrPicking":{"status":"available","phase":"skse_main_thread_task","units":"skyrim_engine_units",
                         "space":"world","devices":picking}}


def method(name, parameters):
    return {"name":name,"params":[{"type":value} for value in parameters],
            "returnType":"none","native":True}


class Clock:
    def __init__(self):
        self.seconds=10.

    def monotonic(self):
        return self.seconds

    def monotonic_ns(self):
        return int(self.seconds*1e9)

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError(f"Invalid sleep {seconds}")
        # Ensure a zero-duration loop expires in the fake clock as in a live run.
        self.seconds += max(CLOCK_SECONDS,seconds)


class Session:
    def __init__(self, clock):
        self.game = {"pid":26,"birth":134408846321829115,"path":r"C:\Games\SkyrimVR.exe"}
        self.clock=clock
        self.state={"gameEdition":"vr","id":"modeled-run",
                    "configuration":{"game_edition":"vr","vr_grip_fixture_transition":RECIPE},
                    "game":self.game.copy(),"port":8921,"ownedWorldGeneration":2,
                    "testProfile":r"C:\MO2\profiles\Autotest-modeled-run",
                    "testProfileName":"Autotest-modeled-run","driverBackend":"file","inputBackend":"driver",
                    "hardwareFrame":drawn_near_object(),
                    "owned":[{"role":"game","identity":self.game.copy()}],
                    "gameplayBootstrap":{"completed":True,"scene":scene(),"menus":menus()},
                    "probeFixtureTransition":{"mode":"cell","completed":True,"afterGame":self.game.copy(),
                           "worldGeneration":2,"cursor":90,"scene":scene(),"menus":menus(),
                           "nativeMarker":{"status":"verified"}},
                    "probeObject":ITEM,"probeObjectLive":True,"probeEventCursor":90,
                    "probeReferenceBinding":{"bindingId":"c"*32,"game":self.game.copy(),"worldGeneration":2,
                             "transitionKey":"probeFixtureTransition","creationCursor":88,"reference":ITEM}}
        world={"game":self.game.copy(),"worldGeneration":2,"runId":"modeled-run","port":8921}
        self.state['hardwareOwner'] = OWNER
        pid, birth = map(int, DRIVER.split('-'))
        self.state['owned'].append({'role':'vr', 'identity':{'pid':pid,'birth':birth,'path':r'C:\VR\vrserver.exe'}})
        self.image={"basename":"SkyrimWorldObserver.dll","sha256":PIN}
        self.state["vrGripCapability"]={"world":world,"provider":self.image,
                                        "observerVersion":"0.2.6","sessionId":"provider-26"}
        prior=observer(18,9_500_000_000,selected=True)
        self.state["vrGripGeometry"]={"after-release":{**vr_pickup.reference_sample(prior,world,ITEM,ITEM_BASE),
            "handWorldPosition":list(POSITION),"referenceWorldPosition":list(POSITION),
            "referenceSceneOrigin":list(POSITION),"handToSceneOriginGameUnits":0.0}}
        self.operations=[]
        self.journal=[]
        self.last_saved=deepcopy(self.state)
        self.saved_at_mutation=[]
        self.mutations=[]
        self.park=vr_grip_continuation.park_frame(tracked())
        self.observe_pose_from=drawn_near_object()
        self.keep_grip_pose=False
        self.item_state="released"
        self.disable_reply={"called":True,"returned":None,"returnedType":"none"}
        self.delete_reply={"called":True,"returned":None,"returnedType":"none"}
        self.sample_id=18
        self.sample_count=0
        self.selected_before_park=False
        self.selected_forever=False
        self.bad_target_forever=False
        self.stale_sample=False
        self.foreign_handle=False
        self.foreign_epoch=False
        self.add_event_after_disable=False
        self.add_event_after_delete=False
        self.retain_after_delete=False
        self.other_cell=False
        self.blocker=None
        self.rollover_reads=0
        self.event=None

    def save(self):
        self.last_saved=deepcopy(self.state)

    def phase(self,name, timeout=None):
        self.journal.append({"kind":"phase","name":name,"timeout":timeout})

    def log(self, kind, **data):
        self.journal.append({"kind":kind,"at":self.clock.monotonic(),**deepcopy(data)})

    def _owned_event(self):
        return {"seq":91,"topic":"scene.cellLoaded","frame":1901,
                "data":{"cell":"QASmoke","formID":207591,"interior":True}}

    def event_request(self,port,route,**kwargs):
        if port!=self.state["port"] or not route.startswith("api/events"):
            raise AssertionError(f"Unexpected endpoint {port} {route}")
        since=int(route.split("=")[1]) if "since=" in route else 90
        pending=[] if self.event is None or self.event["seq"]<=since else [self.event]
        return {"headSeq":max([since,90]+[e["seq"] for e in pending]),"events":deepcopy(pending)}

    def validate_probe_reference(self,timeout=3):
        if self.event:
            raise runner.Blocked("Probe reference invalidated by a player cell transition")
        if not self.state.get("probeObjectLive"):
            raise runner.Blocked("Probe reference is no longer live")
        cursor = self.state['probeEventCursor']
        self.log('owned-save-lifecycle-envelope', runId=self.state['id'], game=self.game,
                 port=self.state['port'], cursorRequested=cursor, loadOrdinal=None, restartOrdinal=None,
                 transitionKey='probeFixtureTransition', envelope={'headSeq':cursor,'events':[]})
        self.log('platform-current-world-validated', game=self.game, generation=2,
                 cursor=cursor, port=self.state['port'])
        return []

    def tool(self,name,args,**_kwargs):
        self.clock.sleep(CLOCK_SECONDS)
        self.operations.append((name,deepcopy(args)))
        result = self._reply(name,args)
        self.log('tool', tool=name, args=args, result=result, port=self.state['port'])
        return result

    def _reply(self,name,args):
        if name=="input" and args.get("action")=="observe":
            return {"source":"physical_openvr", "frame":deepcopy(self.observe_pose_from)}
        if name=="menu" and args.get("action")=="list":
            blocker=self.blocker
            if blocker is None and self.rollover_reads>0:
                blocker=BLOCKER
                self.rollover_reads-=1
            return menus(blocker)
        if name=="inspect" and args["kind"]=="scene":
            return scene({"editorId":"OtherCell","formId":"0x00002000"} if self.other_cell else CELL)
        if name=="inspect" and args["kind"]=="world_observer":
            self.sample_count+=1
            if not self.stale_sample:
                self.sample_id+=1
            return observer(self.sample_id,self.clock.monotonic_ns(),
                            selected=self.selected_forever or self.selected_before_park,
                            bad_target_schema=self.bad_target_forever,
                            item_handle=ITEM_HANDLE+1 if self.foreign_handle else ITEM_HANDLE,
                            native_epoch=NATIVE_EPOCH+1 if self.foreign_epoch else NATIVE_EPOCH,
                            item_state=self.item_state,refs=tuple(args["refs"]))
        if name=="papyrus" and args.get("action")=="describe":
            return {"name":args["script"],"memberFunctions":[method("Disable",["bool"]),method("Delete",[])]}
        if name=="papyrus" and args.get("action")=="call":
            if args["script"]=="HiggsVR" and args["function"]=="GetGrabbedObject":
                return {"called":True,"returned":None,"returnedType":"none"}
            if args["function"]=="Is3DLoaded":
                return {"called":True,"returned":self.item_state=="released","returnedType":"bool"}
            if args["function"] in ("Disable","Delete"):
                self.mutations.append(args["function"])
                self.saved_at_mutation.append(deepcopy(self.last_saved))
                if args.get("self")!={"form":ITEM}:
                    raise AssertionError(f"Unexpected target {args}")
                if args["function"]=="Disable":
                    if self.add_event_after_disable:
                        self.event=self._owned_event()
                    if self.disable_reply.get("called"):
                        self.item_state="disabled"
                    return deepcopy(self.disable_reply)
                if self.add_event_after_delete:
                    self.event=self._owned_event()
                if self.delete_reply.get("called") and not self.retain_after_delete:
                    self.item_state="retired"
                return deepcopy(self.delete_reply)
        raise AssertionError(f"Unexpected operation {name} {args}")


class Controller:
    def __init__(self,session):
        self.s=session
        self.publishes=[]
        self.releases=0
        self.driver=DRIVER
        self.sequence=218
        self.latest=None
        self.deadline=self.release_deadline=None
        self.command=None
        self.release_receipt={'prior': True}
        self.attempted=False
        self.fail_release=False

    @contextmanager
    def scope(self):
        try:
            yield self
        finally:
            if self.attempted:
                self.release()

    def transition(self, action):
        self.sequence+=1
        start=int(self.s.clock.monotonic()*1000)
        publication={"version":2,"owner":OWNER,"sequence":self.sequence,
                     "command":f"{self.sequence:032x}","publishedTickMs":start,"expiresTickMs":start+4000}
        result={"initialPublication":publication,"acknowledgedPublication":publication,
                "driverReceipt":{"acknowledgedByDriver":True,"gameConsumptionProven":False,
                    "controlsNeutral":True,"protocolVersion":2,"rolesUpdated":7,"errorRoles":0,"expired":False,
                    "driverInstance":self.driver,"sequence":self.sequence,"command":publication["command"],
                    "acknowledgedTickMs":start+1}}
        driver = result['driverReceipt']
        driver['publication'] = publication
        driver['rawAcknowledgement'] = (f"SKYRIM_AUTOTEST_ACK 2 {self.driver} {OWNER} {self.sequence} "
                                          f"{publication['command']} {start+1} {start+4000} 7 0 0")
        self.latest=publication
        self.s.log('driver', action=action, frame=self.s.state['hardwareFrame'],
                   result={'published':True, 'publication':publication})
        self.s.log("vr-controller-transition", action=action, **result)
        return result

    def publish(self,frame,hold_seconds):
        self.attempted=True
        self.publishes.append(deepcopy(frame))
        self.s.state["hardwareFrame"]=deepcopy(frame)
        if not self.s.keep_grip_pose:
            self.s.observe_pose_from=tracked(frame)
            self.s.selected_before_park=False
        self.command=self.transition("publish")
        return self.command

    def confirm_current(self,deadline=None):
        if self.command is None:
            raise runner.Blocked("No command to confirm")
        self.s.log('vr-controller-command-current', **self.command)
        return self.command

    def release(self):
        self.attempted=False
        self.command=None
        self.releases+=1
        if self.fail_release:
            raise runner.Blocked("Simulated unknown release")
        self.release_receipt=self.transition("release")
        return self.release_receipt


class GripContinuationObservationTests(unittest.TestCase):
    def test_game_pose_must_match_all_devices_even_with_neutral_buttons(self):
        expected = tracked()
        self.assertTrue(vr_grip_continuation.observed_frame(expected,expected))
        self.assertFalse(vr_grip_continuation.observed_frame(drawn_near_object(),expected))
        changed = deepcopy(expected)
        changed["hmd"]["valid"] = False
        self.assertFalse(vr_grip_continuation.observed_frame(changed,expected))

    def test_only_exact_rollover_pending_and_other_modal_refuses(self):
        ready = vr_grip_continuation.readiness
        self.assertEqual(ready(scene(),menus()),"ready")
        self.assertEqual(ready(scene(),menus(BLOCKER)),"rollover")
        bad=menus(BLOCKER)
        bad['blockedBy'].append({'name':'InventoryMenu'})
        with self.assertRaisesRegex(ValueError,"blocker"):
            ready(scene(),bad)

    def test_missing_or_foreign_target_is_distinct_from_proved_absence(self):
        s=Session(Clock())
        prior=s.state["vrGripGeometry"]["after-release"]
        selected=prior['raw']
        status=vr_grip_continuation.pick_status
        self.assertEqual(status(selected,prior,ITEM),"selected")
        clear=observer(19,9_750_000_000)
        self.assertEqual(status(clear,prior,ITEM),"clear")
        clear['vrPicking']['devices']['right']['targetStatus']='unavailable'
        current=vr_pickup.reference_sample(clear,prior['world'],ITEM,ITEM_BASE,prior)
        with self.assertRaisesRegex(ValueError,"unavailable or foreign"):
            status(clear,current,ITEM)

    def test_native_retirement_accepts_exact_disabled_observation_only(self):
        s=Session(Clock())
        before=s.state["vrGripGeometry"]["after-release"]
        disabled=observer(19,9_750_000_000,item_state='disabled')
        sample=vr_pickup.reference_sample(disabled,before["world"],ITEM,ITEM_BASE,before)
        vr_grip_continuation.reference_stage(sample,"disabled")
        with self.assertRaisesRegex(ValueError,"retired"):
            vr_grip_continuation.reference_stage(sample,"retired")


class FixtureSelfTest(unittest.TestCase):
    def test_shaped_original_and_new_observer_witnesses_distinguish_target(self):
        s=Session(Clock())
        before=s.state["vrGripGeometry"]["after-release"]
        self.assertTrue(vr_pickup.exact_selection(before,ITEM,"right"))
        after=observer(19,9_750_000_000)
        after=vr_pickup.reference_sample(after,before["world"],ITEM,ITEM_BASE,before)
        self.assertFalse(vr_pickup.exact_selection(after,ITEM,"right"))
        self.assertEqual(after["itemHandle"],before["itemHandle"])

    def test_same_neutral_masks_can_hide_wrong_pose(self):
        self.assertTrue(vr_pickup.input_matches(drawn_near_object(),tracked(),"right"))
        self.assertNotEqual(drawn_near_object()["right"]["matrix"],tracked()["right"]["matrix"])

    def test_default_control_captures_each_owned_command_once(self):
        s=Session(Clock())
        c=Controller(s)
        with c.scope():
            reply=c.publish(s.park,2)
            self.assertEqual(reply,c.confirm_current())
        self.assertEqual(len(c.publishes),1)
        self.assertEqual(c.releases,1)
        self.assertGreater(c.release_receipt["initialPublication"]["sequence"],
                           reply["initialPublication"]["sequence"])


class ContinuationSupport:

    def setUp(self):
        self.clock=Clock()
        self.s=Session(self.clock)
        self.controller=Controller(self.s)
        self.enterContext(patch("time.monotonic",side_effect=self.clock.monotonic))
        self.enterContext(patch("time.monotonic_ns",side_effect=self.clock.monotonic_ns))
        self.enterContext(patch("time.sleep",side_effect=self.clock.sleep))
        self.enterContext(patch.object(native,"alive",return_value=True))
        self.enterContext(patch.object(native,"identity",side_effect=lambda *_: self.s.game.copy()))
        self.enterContext(patch.object(runner.transport,"request",side_effect=self.s.event_request))

    def transfer(self):
        return vr_grip_continuation.retire(self.s,self.controller,self.s.park,ITEM)

    def refused(self, before_mutation=True):
        with self.assertRaises((AssertionError,TimeoutError,ValueError,runner.Blocked)):
            self.transfer()
        if before_mutation:
            self.assertEqual(self.s.mutations,[])
        self.assertLessEqual(len(self.controller.publishes),1)

class ContinuationTests(ContinuationSupport, unittest.TestCase):
    def test_observed_neutral_after_one_rollover_does_retire_in_order(self):
        self.s.rollover_reads=1
        self.transfer()
        self.assertEqual(self.s.mutations,["Disable","Delete"])
        self.assertEqual(len(self.controller.publishes),1)
        self.assertEqual(self.controller.releases,1)
        self.assertIs(self.s.state["probeObjectLive"],False)
        self.assertGreaterEqual(self.s.sample_count,5)

    def test_forward_neutral_frame_never_authorizes_retirement(self):
        self.s.park=tracked()
        self.refused()
        self.assertEqual(self.controller.publishes,[])

    def test_clean_menu_and_zero_masks_do_not_accept_old_grip_pose(self):
        self.s.keep_grip_pose=True
        self.assertTrue(vr_pickup.input_matches(self.s.observe_pose_from,self.s.park,"right"))
        self.refused()

    def test_current_pick_or_unknown_device_refuse_despite_clean_menu(self):
        for field in ("selected_forever","bad_target_forever"):
            with self.subTest(field=field):
                self.s=Session(self.clock)
                self.controller=Controller(self.s)
                setattr(self.s,field,True)
                self.refused()

    def test_stale_or_foreign_observer_refuses_before_mutation(self):
        for field in ("stale_sample","foreign_handle","foreign_epoch","other_cell"):
            with self.subTest(field=field):
                self.s=Session(self.clock)
                self.controller=Controller(self.s)
                setattr(self.s,field,True)
                self.refused()

    def test_other_blocker_never_attempts_menu_close(self):
        self.s.blocker="InventoryMenu"
        self.refused()
        self.assertFalse(any(name=="menu" and args.get("action")=="close"
                             for name,args in self.s.operations))

    def test_rollover_timeout_never_dispatches_fixture_mutation(self):
        self.s.blocker=BLOCKER
        self.refused()

    def test_ambiguous_disable_never_dispatches_delete(self):
        self.s.disable_reply={"called":False,"returned":None,"returnedType":"none"}
        self.refused(before_mutation=False)
        self.assertEqual(self.s.mutations,["Disable"])

    def test_cell_event_even_to_same_numeric_cell_invalidates_before_delete(self):
        self.s.add_event_after_disable=True
        self.refused(before_mutation=False)
        self.assertEqual(self.s.mutations,["Disable"])

    def test_cell_event_after_delete_refuses_continuation_independently(self):
        self.s.add_event_after_delete=True
        self.refused(before_mutation=False)
        self.assertEqual(self.s.mutations,["Disable","Delete"])

    def test_delete_ack_without_native_retirement_is_not_success(self):
        self.s.retain_after_delete=True
        self.refused(before_mutation=False)
        self.assertEqual(self.s.mutations,["Disable","Delete"])

    def test_unknown_delete_intent_is_never_replayed(self):
        self.s.delete_reply={"called":False,"returned":None,"returnedType":"none"}
        self.refused(before_mutation=False)
        self.assertEqual(self.s.mutations,["Disable","Delete"])
        with self.assertRaises((AssertionError,TimeoutError,ValueError,runner.Blocked)):
            self.transfer()
        self.assertEqual(self.s.mutations,["Disable","Delete"])
    def test_ambiguous_release_cannot_publish_success(self):
        self.controller.fail_release=True
        self.refused(before_mutation=False)
        self.assertEqual(self.controller.releases,1)

class ContinuationArchiveTests(ContinuationSupport, unittest.TestCase):
    # Reuse the exact live helpers, then exercise the independent archive reader.
    def prepare_archive(self):
        self.s.phase("calibrate-neutral-pose")
        with self.controller.scope():
            self.controller.publish(self.s.park,3)
            vr_grip_continuation.calibrate(self.s,self.controller,self.s.park)
        self.s.observe_pose_from=drawn_near_object()
        self.s.log('probe-reference-bind-intent', runId=self.s.state['id'],
                   probeBinding=self.s.state['probeReferenceBinding'])
        self.s.log('vr-grip-geometry', stage='after-release', sampleId=18)
        self.controller.publishes.clear()
        self.controller.releases=0
        self.s.rollover_reads=1
        self.transfer()
        self.s.log('phase', name='scenario: post-grip world',
                   scenarioStep={'section':'postSteps', 'index':0})
        return self.s.journal

    def archive(self, rows):
        with TemporaryDirectory() as tmp:
            directory=Path(tmp)
            content=''.join(json.dumps(row)+'\n' for row in rows)
            (directory/'steps.jsonl').write_text(content, encoding='utf-8', newline='\n')
            return qualification_vr_continuation.verify(directory,self.s.state,ITEM)

    def test_archive_replays_original_pose_lifecycle_retirement_and_continuation(self):
        rows=self.prepare_archive()
        checked=self.archive(rows)
        self.assertEqual(checked['reference'], ITEM)
        self.assertEqual(len(checked['sourceLines']['observations']),5)
        self.assertTrue(any(row.get('pick')=='clear' and row.get('readiness')=='rollover' for row in rows))

    def test_archive_refuses_fabricated_summary_without_matching_original_pose(self):
        rows=self.prepare_archive()
        done=False
        for index,row in enumerate(rows):
            if row.get('kind')=='vr-grip-continuation-observed' and row.get('readiness')=='ready':
                for previous in reversed(rows[:index]):
                    if previous.get('tool')=='input':
                        previous['result']['frame']=drawn_near_object()
                        done=True
                        break
                break
        self.assertTrue(done)
        with self.assertRaisesRegex(ValueError, 'in-game park pose'):
            self.archive(rows)

    def test_archive_rejects_forward_frame_with_away_pose_receipt(self):
        rows=self.prepare_archive()
        next(row for row in rows if row.get('kind')=='vr-grip-continuation-calibrated')['frame']=tracked()
        with self.assertRaisesRegex(ValueError,'right-controller away pose'):
            self.archive(rows)

    def test_legacy_archive_keeps_original_receipt_rules(self):
        rows=self.prepare_archive()
        self.s.state['vrGripContinuation'].pop('poseRecipe')
        for row in rows:
            if row.get('kind')=='vr-grip-continuation-start':
                row['schemaVersion']=1
            row.pop('poseRecipe',None)
        self.assertEqual(self.archive(rows)['reference'], ITEM)

    def test_archive_requires_current_route_receipts(self):
        rows=self.prepare_archive()
        rows=[r for r in rows if r.get('kind')!='vr-grip-continuation-completed']
        with self.assertRaisesRegex(ValueError,'one original calibration'):
            self.archive(rows)


if __name__=="__main__":
    unittest.main()
