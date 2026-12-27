"""Virtual controllers, HIGGS hand fixtures and measured reaches for VR."""
import copy
import math
import time

from . import actor_domain, legacy_adapters, vr_button, vr_hand_motion, vr_melee
from .platform_client import PlatformClient
from .platform_math import vector
from .readiness_state import menus_block_gameplay, world_loaded

ACTIONS = {*vr_button.ACTIONS, vr_hand_motion.ACTION, vr_melee.ACTION, 'pose_and_grip',
           'reach_and_grip_reference', 'release_reference', 'release_all', 'release_hand'}


def validate(operation, req):
    from . import grip_exchange, vr_hardware_pickup
    return (vr_hardware_pickup.validate(operation, req) or vr_button.validate(operation, req)
            or vr_hand_motion.validate(operation, req) or vr_melee.validate(operation, req)
            or grip_exchange.validate(operation, req))


class VRController(PlatformClient):
    def frame(self):
        from .hardware import neutral
        return copy.deepcopy(self.s.state.get('hardwareFrame') or neutral())

    def publish(self, frame, duration):
        return self.call('driver', {'action': 'publish', 'frame': frame,
                                   'holdSeconds': 30})

    def reference_center(self, ref, hand=None):
        """Native bounds plus observed row-major scene transform; no guessed Euler order."""
        from .platform_math import world_bounds_center
        self.guard_world()
        if not hasattr(self, '_grip_bounds'): self._grip_bounds = {}
        if ref not in self._grip_bounds:
            observed = actor_domain.reference(self.call, ref, strict=False)
            bounds = observed.get('bounds')
            if not isinstance(bounds,dict):
                from .config import P
                if P.value.get('native_runtime_fixtures') is True:
                    from .runtime_items import identity
                    base=identity(self,ref,reference=True)
                    reported=observed.get('base',{}).get('formId')
                    if (not isinstance(reported,str) or int(reported,16)!=int(base['runtimeId'],16)):
                        raise ValueError('Native bounds base differs from exact inspected reference')
                    bounds=base.get('bounds')
                    self.s.log('platform-reference-native-base-bounds',reference=ref,item=base,
                               basis='actual registered reference base TESBoundObject OBND; ref GetBoundMin/Max unavailable; not inferred mesh or collision bounds')
            if not isinstance(bounds,dict):
                raise ValueError('Exact native model bounds unavailable')
            if bounds.get('min')==bounds.get('max'):
                raise ValueError('Native model bounds have no extent')
            self._grip_bounds[ref]=bounds
        query={'kind':'world_observer','refs':[ref]}
        names = None
        if hand:
            names = (['NPC L UpperArm [LUar]', 'NPC L Forearm [LLar]', 'NPC L Hand [LHnd]']
                     if hand == 'left' else ['NPC R UpperArm [RUar]', 'NPC R Forearm [RLar]', 'NPC R Hand [RHnd]'])
            # FP arms are a controller-following model, not a body anchor.
            # Keep the actual FP hand for the HIGGS palm/servo; derive the
            # workspace exclusively from the loaded third-person arm chain.
            query['nodes']=[{'ref':'0x14','name':name,'firstPerson':False} for name in names]
            query['nodes'].append({'ref':'0x14','name':names[-1],'firstPerson':True})
            query['nodes'].append({'ref':'0x14','name':'NPC Head [Head]','firstPerson':False})
        snapshot=self.call('inspect',query)
        if snapshot.get('ok') is not True or snapshot.get('units')!='skyrim_engine_units' or snapshot.get('space')!='world':
            raise ValueError('Observer grip target units/space unavailable')
        key, row, _ = actor_domain.anchor_result(snapshot, actor_domain.form(ref))
        if not row['loaded3D']:
            raise ValueError('Observed grip reference identity/generation unavailable')
        identity = row['identity']
        if not hasattr(self,'_grip_identity'):self._grip_identity={}
        if ref in self._grip_identity and self._grip_identity[ref]!=key:
            raise ValueError('Grip target incarnation/session/generation changed')
        self._grip_identity[ref]=key
        center=world_bounds_center(self._grip_bounds[ref],row.get('sceneTransform') or {})
        self.s.log('platform-reference-bounds-center',reference=ref,identity=identity,
                   observerSession=snapshot['sessionId'],sampleId=snapshot.get('sampleId'),
                   bounds=self._grip_bounds[ref],sceneTransform=row['sceneTransform'],centerGameUnits=center,
                   basis='native local model bounds transformed by observed scene root; not physical collision COM')
        if names:
            nodes=snapshot.get('nodes',[])
            points=[]
            player_identity=None
            for name,first in [(name,False) for name in names]+[(names[-1],True),('NPC Head [Head]',False)]:
                exact=[node for node in nodes if node.get('name')==name and node.get('firstPerson') is first and int(node.get('form','0'),16)==0x14]
                if len(exact)!=1 or exact[0].get('status')!='available':
                    raise ValueError('Observed body reach node unavailable: '+name)
                node=exact[0];ident=node.get('identity',{})
                point=node.get('world',{}).get('translation')
                if (int(ident.get('form','0'),16)!=0x14 or ident.get('loadGeneration')!=snapshot['loadGeneration'] or
                        type(ident.get('runtimeHandle')) is not int or ident['runtimeHandle']<=0 or
                        not isinstance(point,list) or len(point)!=3 or
                        any(type(v) not in (int,float) or not math.isfinite(v) for v in point)):
                    raise ValueError('Observed body node identity/coordinates unavailable')
                if player_identity is not None and player_identity!=ident:raise ValueError('Observed body node identities differ')
                player_identity=ident;points.append(point)
                if first:self._reach_hand_transform=copy.deepcopy(node['world'])
            self._reach_body={'shoulder':points[0],'elbow':points[1],'armHand':points[2],'hand':points[3],'head':points[4]}
            player_key=(snapshot['sessionId'],snapshot['loadGeneration'],player_identity['runtimeHandle'])
            if hasattr(self,'_reach_player_identity') and self._reach_player_identity!=player_key:
                raise ValueError('Body reach player identity changed')
            self._reach_player_identity=player_key
            # VR rig origins are used only by the optional physical crouch.
            # Keep absence explicit; ordinary reaches need no rig fallback.
            picking=snapshot.get('vrPicking',{})
            self._reach_rig=None
            if picking.get('status')=='available' and picking.get('units')=='skyrim_engine_units' and picking.get('space')=='world':
                from .platform_math import world_translation
                rig=picking.get('nodes',{})
                roles={'head':('uprightHmd','UprightHmdNode'),'left':('leftWand','LeftWandNode'),'right':('rightWand','RightWandNode')}
                if all(rig.get(role,{}).get('status')=='available' and rig[role].get('name')==name for role,name in roles.values()):
                    self._reach_rig={key:world_translation(rig[role]['world']) for key,(role,_) in roles.items()}
            self.s.log('platform-reach-body-geometry',snapshot=snapshot,hand=hand,
                       basis='third-person arm chain for body workspace; first-person hand for physical palm/servo; same native sample/incarnation')
        return center

    def reach_target(self,ref,hand,columns):
        from .platform_math import palm_cast_target
        geometry=self.s.state.get('configuration',{}).get('physical_grip_geometry')
        if not isinstance(geometry,dict):
            raise ValueError('Pinned provider physical grip geometry required')
        if not hasattr(self,'_near_distance_verified'):
            actual=self.pap('HiggsVR','GetSetting',['NearCastDistance'])
            if type(actual) not in (int,float) or not math.isfinite(actual) or abs(actual-geometry['nearCastDistanceMetres'])>1e-5:
                raise ValueError('Actual HIGGS near distance differs from pinned grip geometry')
            self._near_distance_verified=True
        center=self.reference_center(ref,hand)
        self._reach_center=list(center)
        target=palm_cast_target(center,self._reach_hand_transform,geometry,columns,hand)
        self.s.log('platform-palm-cast-target',reference=ref,hand=hand,centerGameUnits=center,
                   handTransform=self._reach_hand_transform,geometry=geometry,targetHandGameUnits=target,
                   basis='observed hand transform and pinned provider near-cast model; not selection acknowledgement')
        return target

    def hand_xyz(self, hand):
        node = 'NPC L Hand [LHnd]' if hand == 'left' else 'NPC R Hand [RHnd]'
        return [self.pap('NetImmerse', 'GetNodeWorldPosition' + a, [{'form': '0x14'}, node, True]) for a in 'XYZ']

    def held(self, req):
        if 'probeObject' in self.s.state:
            self.guard_world()
        window = req.get('continuityWindowSeconds', 0)
        first = None
        samples = []
        finish = None
        while True:
            current = self.pap('HiggsVR', 'GetGrabbedObject', [req['hand'] == 'left'])
            if current is not None and (not isinstance(current, dict) or not current.get('formId')):
                raise ValueError('Held-reference identity is unavailable, not an empty hand')
            if 'probeObject' in self.s.state:
                self.guard_world()
            fid = current.get('formId') if isinstance(current, dict) else None
            samples.append({'monotonicSeconds': time.monotonic(), 'referenceId': fid})
            if len(samples) == 1:
                first = fid
                finish = samples[0]['monotonicSeconds'] + window
            if fid != first: raise AssertionError('Held reference changed within requested continuity window')
            if time.monotonic() >= finish: break
            self.pause(min(.1, max(0, finish - time.monotonic())))
        value = {'occupied': first is not None, 'reference': {'id': first},
                 'samples': samples, 'sampledContinuitySeconds': samples[-1]['monotonicSeconds']-samples[0]['monotonicSeconds'],
                 'continuityBasis': 'bounded sampled HIGGS references; intervals unobserved'}
        gaps = [b['monotonicSeconds']-a['monotonicSeconds'] for a,b in zip(samples, samples[1:])]
        value['continuousHold'] = {'seconds': value['sampledContinuitySeconds'] if first else 0,
                                   'basis': 'same exact reference at every bounded sample; not an atomic event stream',
                                   'maximumSampleGapSeconds': max(gaps, default=0),
                                   'unobservedIntervals': True}
        if window and max(gaps, default=0) > .5:
            raise ValueError('Held-reference sampler gap exceeds qualified maximum .5 seconds')
        if first:
            value['item'] = self.item(first)
            raw = self.call('inspect', {'kind': 'refs', 'formId': first})
            row = actor_domain.reference_row(raw, first)
            count = row.get('quantityItems')
            if count is None and req.get('requireQuantity') is False:
                value.update(quantityStatus='unavailable', quantityBasis='inspect refs did not report quantityItems')
            elif type(count) is not int or count < 1:
                raise ValueError('Actual held-reference quantity unavailable')
            else:
                value['quantity'] = {'items': count}
                value['quantityBasis'] = 'native reference count after held sampling; sequential non-atomic read'
            value['quantityProviderObservation'] = raw
            if req.get('requireHandle') or req.get('requireQuantity') is False:
                base = row.get('base')
                if (not isinstance(base, dict)
                        or actor_domain.form(base.get('formId')) != actor_domain.form(value['item'].get('runtimeId'))):
                    raise ValueError('Held reference base differs from the native item observation')
                if req.get('requireHandle'):
                    value['reference']['incarnation'] = self.reference_incarnation(first)
                last = self.pap('HiggsVR', 'GetGrabbedObject', [req['hand'] == 'left'])
                if not isinstance(last, dict) or last.get('formId') != first:
                    raise ValueError('HIGGS held reference changed during identity readback')
                value['identityBasis'] = 'HIGGS reads bracket native item and reference data; intervals unobserved'
        if 'referenceTag' in req: value['matchesRequestedReference'] = first == self.tagged(req)
        if 'item' in req:
            wanted=self.resolve(req['item'])
            value['matchesRequestedItem']=bool(first and int(value['item']['runtimeId'],16)==int(wanted,16))
        if 'probeObject' in self.s.state: self.guard_world()
        return {'hand': value}

    @staticmethod
    def _only_rollover(menus):
        from .vr_grip_continuation import ROLLOVER
        from .readiness_state import OFFICIAL_MENU_CONTRACT
        if menus_block_gameplay(menus, allowed=ROLLOVER, required=True):
            return False
        if set(menus['openMenus']) != {'HUD Menu', ROLLOVER}:
            return False
        if menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT:
            # This adapter supplies the blocker name but no individual flags.
            return 'menuStates' not in menus
        row = next(item for item in menus['menuStates'] if item['name'] == ROLLOVER)
        return (all(row.get(key) is False for key in ('pausesGame', 'modal', 'freezeFramePause', 'usesMenuContext'))
                and all(type(row.get(key)) is bool for key in ('alwaysOpen', 'usesCursor')))

    def _held_rollover(self, menus, scene, hand):
        """Allow movement of an occupied hand only, never dismiss a prompt or start a grab."""
        if not self._only_rollover(menus):
            return False
        self.guard_world()
        before = self.pap('HiggsVR', 'GetGrabbedObject', [hand == 'left'])
        if not isinstance(before, dict) or not before.get('formId'):
            return False
        ref = actor_domain.form(before['formId'])
        current = self.call('menu', {'action': 'list', 'includeFlags': True})
        if not self._only_rollover(current):
            return False
        later = self.call('inspect', {'kind': 'scene'})
        if (not world_loaded(later, scene['cell']['editorId']) or not scene['cell'].get('formId')
                or scene['cell']['formId'] != later['cell'].get('formId')):
            return False
        days = (scene.get('daysPassed'), later.get('daysPassed'))
        if not all(type(day) in (float, int) and math.isfinite(day) for day in days) or days[1] <= days[0]:
            return False
        after = self.pap('HiggsVR', 'GetGrabbedObject', [hand == 'left'])
        if not isinstance(after, dict) or after.get('formId') != before['formId']:
            return False
        self.guard_world()
        self.s.log('platform-held-rollover', hand=hand, reference=ref, cell=scene['cell']['formId'],
                   daysPassed=days, flagsAvailable='menuStates' in current,
                   basis='same sampled HIGGS hand and reference in advancing gameplay, HUD and rollover only')
        return True

    def recover_input_gate(self, menus, *, moving_hand=None):
        if not menus_block_gameplay(menus): return
        from .bootstrap import wait_gameplay_ready
        from .owned_saves import BoundSession
        scene = self.call('inspect', {'kind':'scene'})
        cell = scene.get('cell', {}).get('editorId')
        if not world_loaded(scene):
            raise AssertionError('Physical action requires the already loaded subject world')
        if moving_hand in ('left', 'right') and self._held_rollover(menus, scene, moving_hand):
            return
        self.s.log('platform-input-readiness-recovery', menus=menus, scene=scene,
                   subjectActionReplayed=False)
        wait_gameplay_ready(BoundSession(self), cell, False, deadline=self.end)
        self.guard_world()

    def controller(self, req):
        action = req['action']
        from . import grip_exchange
        if action in vr_button.ACTIONS:
            return vr_button.perform(self, req)
        if action == vr_hand_motion.ACTION:
            return vr_hand_motion.perform(self, req)
        if action == vr_melee.ACTION:
            return vr_melee.perform(self, req)
        if action == grip_exchange.ACTION:return grip_exchange.perform(self,req)
        if adapter := legacy_adapters.route(req):
            return adapter.pose(self, req)
        if action == 'release_all':
            observed = self.call('driver', {'action': 'release'})
            self.pause(req.get('settleSeconds', 0))
            return observed
        from .vr_probe import ensure_owned_focus
        self.remaining()
        ensure_owned_focus(self.s, {}, 'platform-controller-owned-focus', deadline=self.end)
        if action != 'release_reference':
            menus = self.call('menu', {'action':'list','includeFlags':True})
            self.recover_input_gate(menus, moving_hand=req['hand'] if action == 'pose_and_grip' else None)
        frame = self.frame()
        hand = req['hand']
        other = 'right' if hand == 'left' else 'left'
        if action == 'pose_and_grip':
            xyz = vector(req['trackingPosition'])
            qx, qy, qz, qw = req['trackingOrientation']['quaternionXYZW']
            frame[hand]['matrix'] = [1-2*(qy*qy+qz*qz), 2*(qx*qy-qz*qw), 2*(qx*qz+qy*qw), xyz[0],
                                     2*(qx*qy+qz*qw), 1-2*(qx*qx+qz*qz), 2*(qy*qz-qx*qw), xyz[1],
                                     2*(qx*qz-qy*qw), 2*(qy*qz+qx*qw), 1-2*(qx*qx+qy*qy), xyz[2]]
            for role, point in [('hmd', vector(req['referenceHeadPosition'])), (other, vector(req['otherHandPosition']))]:
                frame[role]['matrix'] = [1,0,0,point[0],0,1,0,point[1],0,0,1,point[2]]
            frame[other]['controller'].update(pressed=0, touched=0, axes=[[0,0] for _ in range(5)])
        if action == 'reach_and_grip_reference':
            ref = self.tagged(req)
            frame[hand]['controller'].update(pressed=0, touched=0, axes=[[0,0] for _ in range(5)])
            self.publish(frame, 10)
            self.pause(.5)
            baseline = self.hand_xyz(hand)
            columns = []
            # Measure the local tracking-to-skeleton Jacobian through physical poses.
            for index in (3,7,11):
                probe = copy.deepcopy(frame)
                probe[hand]['matrix'][index] += .05
                self.publish(probe, 10)
                self.pause(.25)
                measured = self.hand_xyz(hand)
                columns.append([(measured[i]-baseline[i])/.05 for i in range(3)])
                self.publish(frame, 10)
                self.pause(.15)
            target = self.reach_target(ref, hand, columns)
            reference_position = list(self._reach_center)
            from .platform_math import solve3, body_reach_envelope
            start_tracking = [frame[hand]['matrix'][index] for index in (3,7,11)]
            self.s.log('platform-reach-geometry', reference=ref, referenceBoundsCenterGameUnits=reference_position,
                       targetPalmGameUnits=target, trackingStartMetres=start_tracking,
                       measuredGameUnitsPerMetre=columns, legacyMaximumReachMetres=req['maximumReachMetres'],
                       reachPolicy='incremental-observed-body-envelope; legacy travel budget superseded by owner direction',
                       approachBasis='observed transformed center at pinned provider palm near-cast endpoint; selection unobserved')
            progress_at=time.monotonic()
            previous_hand=None
            from .reach_posture import ReachPosture
            posture=ReachPosture(self,frame,columns)
            for _ in range(256):
                # Track the actual dynamic target, rather than pressing at a
                # stale point after a teleported hand has displaced it.
                target = self.reach_target(ref, hand, columns)
                previous_height=frame['hmd']['matrix'][7]
                target,envelope=posture.ensure(ref,hand,target)
                if frame['hmd']['matrix'][7]<previous_height:
                    # ensure returned only after actual body-lowering evidence.
                    # This is genuine body progress; the original deadline and
                    # independent crouch travel bound still apply.
                    previous_hand=None;progress_at=time.monotonic()
                current = self._reach_body['hand']
                if math.dist(current, target) < 2: break
                if previous_hand is None or math.dist(previous_hand,current)>=.25:
                    previous_hand=list(current);progress_at=time.monotonic()
                elif time.monotonic()-progress_at>5:
                    raise AssertionError('Physical hand made no observed progress for five seconds')
                delta = solve3(columns, [target[i]-current[i] for i in range(3)])
                total = [frame[hand]['matrix'][index] + change - origin
                         for index, change, origin in zip((3,7,11), delta, start_tracking)]
                distance = math.sqrt(sum(v*v for v in delta))
                fraction = min(1., .01/distance)
                delta = [v*fraction for v in delta]
                self.s.log('platform-reach-position', handPositionGameUnits=current,
                           targetHandGameUnits=target, totalTrackingDisplacementMetres=total,
                           trackingIncrementMetres=delta,bodyEnvelope=envelope)
                for index, change in zip((3,7,11), delta): frame[hand]['matrix'][index] += change
                self.publish(frame, 10)
                self.pause(.1)
            else: raise AssertionError('Controller could not reach exact fixture reference')
        if action == 'release_reference': self.tagged(req)
        grip = req.get('grip', 'open') if action != 'release_reference' else 'open'
        if action == 'reach_and_grip_reference':
            # Pose delivery can work while game input is suspended. Recheck the
            # owned foreground and neutral interval before the single rising edge.
            ensure_owned_focus(self.s, {}, 'platform-grip-owned-focus', deadline=self.end)
            self.publish(frame, .5)
            self.pause(.5)
            menus = self.call('menu', {'action': 'list', 'includeFlags': True})
            if menus_block_gameplay(menus):
                self.recover_input_gate(menus)
                menus = self.call('menu', {'action':'list','includeFlags':True})
            can_grab = self.pap('HiggsVR', 'CanGrabObject', [hand == 'left'])
            current_target = self.reach_target(ref, hand, columns)
            reference_position = list(self._reach_center)
            hand_position = self._reach_body['hand']
            self.s.log('platform-grip-readiness', menus=menus, canGrab=can_grab,
                       handPositionGameUnits=hand_position,
                       referencePositionGameUnits=reference_position,
                       currentTargetHandGameUnits=current_target)
            body_reach_envelope(columns,self._reach_body['shoulder'],self._reach_body['elbow'],self._reach_body['armHand'],current_target)
            if menus_block_gameplay(menus):
                raise AssertionError('Gameplay input blocked by an open menu')
            if can_grab is not True:
                raise AssertionError('HIGGS hand is not ready for physical acquisition')
            if math.dist(hand_position, current_target) >= 3:
                raise AssertionError('Fixture reference moved away before physical grip')
        frame[hand]['controller'].update(pressed=4 if grip == 'closed' else 0,
                                         touched=0,
                                         axes=[[0,0] for _ in range(5)])
        if action == 'pose_and_grip':
            from .platform_math import pose_frames
            start = self.frame()
            frames = list(pose_frames(start, frame))
            if len(frames)*.05 + req.get('durationSeconds', 1) >= self.remaining():
                raise TimeoutError('Insufficient operation time for bounded pose motion')
            self.s.log('platform-smooth-pose', frames=len(frames), maximumStepMetres=.01,
                       gripPolicy='preserve previous buttons during motion; requested grip at endpoint')
            for intermediate in frames:
                self.publish(intermediate, 10)
                self.pause(.05)
        duration = req.get('durationSeconds', req.get('holdSeconds', req.get('settleSeconds', 1)))
        response = self.publish(frame, duration)
        self.pause(duration)
        if action=='release_hand':
            self.s.log('platform-hand-release-issued',hand=hand,posePreserved=True,
                       otherHandInputPreserved=True,reapproachPerformed=False,
                       publication=response,observedGameplaySuccess=None)
        if action == 'reach_and_grip_reference':
            held = self.pap('HiggsVR', 'GetGrabbedObject', [hand == 'left'])
            self.s.log('platform-physical-grip-observation', requestedReference=ref, held=held,
                       acceptedAsSubjectResult=False)
            if not isinstance(held, dict) or held.get('formId') != ref:
                # Input.observe can dispatch controller callbacks and release a
                # held object. Preserve the failed actual identity, without
                # altering state before the following exact-reference assertion.
                self.s.log('platform-failed-grip-identity',requestedReference=ref,held=held,
                           inputObservationOmitted='controller reads may dispatch callbacks')
        return {'inputIssued': True, 'observedGameplaySuccess': None, 'publication': response}

    def hand_fixture(self, req):
        action = req['action']
        if action == 'tag_held_reference':
            references=self.s.state.setdefault('platformReferences',{})
            tag=req['referenceTag']
            if tag in references or tag in self.s.state.get('invalidatedReferenceTags',[]) or len(references)>=16:
                raise ValueError('Held reference tag already used/invalidated or limit16 reached')
            self.guard_world()
            before=self.pap('HiggsVR','GetGrabbedObject',[req['hand']=='left'])
            if not isinstance(before,dict) or not before.get('formId'):
                raise ValueError('No actual held reference to tag')
            ref=before['formId'];incarnation=self.reference_incarnation(ref)
            after=self.pap('HiggsVR','GetGrabbedObject',[req['hand']=='left'])
            if not isinstance(after,dict) or after.get('formId')!=ref:
                raise ValueError('Held reference changed while tagging')
            self.guard_world()
            references[tag]={'id':ref,'incarnation':incarnation}
            self.s.save()
            return {'reference':{'id':ref,'incarnation':incarnation},
                    'identityBasis':'HIGGS held reads bracket Observer runtime handle; unobserved intervals remain'}
        if action == 'place_fixture_reference_in_hand':
            ref = self.tagged(req)
            frame = self.frame()
            frame[req['hand']]['controller'].update(pressed=4, touched=0)
            self.publish(frame, req.get('settleSeconds', 1.2))
            self.pap('HiggsVR', 'GrabObject', [{'form': ref}, req['hand'] == 'left'])
            self.pause(req.get('settleSeconds', 1.2))
            return self.held(req)
        raise ValueError('Unsupported hand fixture')


def initialize(session, configuration):
    """Explicit platform initial pose, before subject steps and bounded reaches."""
    positions = configuration.get('controller_start_positions_metres')
    from .platform import Backend
    if not session.state.get('gameplayBootstrap', {}).get('completed'):
        raise ValueError('Controller platform fixture must follow common gameplay readiness')
    if session.state.get('inputBackend') != 'driver' or session.state.get('driverBackend') != 'file':
        raise ValueError('Initial controller pose requires the owned file-driver backend')
    from .hardware import neutral
    frame = copy.deepcopy(session.state.get('hardwareFrame') or neutral())
    for hand in ('left', 'right'):
        for index, value in zip((3,7,11), positions[hand]): frame[hand]['matrix'][index] = value
        frame[hand]['controller'].update(pressed=0, touched=0, axes=[[0,0] for _ in range(5)])
    session.phase('platform-controller-initialization', 15)
    from .vr_probe import ensure_owned_focus
    ensure_owned_focus(session, {}, 'platform-initialization-owned-focus')
    backend = Backend(session, time.monotonic()+15)
    # Common executor setup, before any subject operation. Loading a save can
    # leave controls disabled even with a loaded player and HUD-only menus.
    backend.pap('Game', 'EnablePlayerControls', [True]*8+[0])
    controls = {name: backend.pap('Game', name) for name in (
        'IsMovementControlsEnabled', 'IsFightingControlsEnabled',
        'IsLookingControlsEnabled', 'IsActivateControlsEnabled')}
    session.log('platform-gameplay-controls', observed=controls, subjectAction=False)
    if any(value is not True for value in controls.values()):
        raise AssertionError('Gameplay controls remain disabled after common platform initialization')
    publication = session.tool('driver', {'action': 'publish', 'frame': frame, 'holdSeconds': 30})
    session.log('platform-controller-start-pose', positionsMetres=positions,
                publication=publication, subjectAction=False, consumedByGameNotProven=True)
