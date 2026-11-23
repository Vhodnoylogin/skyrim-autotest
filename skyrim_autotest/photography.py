"""Generic disposable NPC photography. Source support is not live qualification.

All engine mutations execute once after durable intent. Metadata is measured;
provider-eye equivalence and rendered visibility need separate live qualification.
"""
import copy
import hashlib
import math
from pathlib import Path
import re
import time

from .actor_domain import actor_spec, anchor, base_state, bounded, form, returned_form
from .actor_scene import selector
from . import photography_region
from .restart_budget import digest

ACTIONS = {'create_fixture_actor', 'configure_fixture_actor', 'set_fixture_body_morphs',
           'update_fixture_body_model', 'clear_fixture_body_morph_key', 'frame_fixture_actor',
           'capture_fixture_photo', 'restore_fixture_photography_state'}
READS = {'fixture-actor-state', 'fixture-body-morphs'}
_READBACK_ACTIONS = {'configure_fixture_actor', 'frame_fixture_actor', 'capture_fixture_photo',
                     'restore_fixture_photography_state'}


def require_readback_edition(edition):
    if edition != 'vr':
        raise ValueError('Fixture photography readback requires VR. Skyrim SE needs a flat camera and projection provider.')


def readback_steps(steps):
    operations = set()
    for step in steps:
        tool = step.get('tool')
        if tool == 'photography_readback':
            operations.add(tool)
        if tool == 'platform':
            args = step.get('args', {})
            request = args.get('request', {})
            if args.get('operation') == 'object.perform' and request.get('action') in _READBACK_ACTIONS:
                operations.add(request['action'])
            if args.get('operation') == 'world.read' and request.get('observation') in READS:
                operations.add(request['observation'])
    return operations


def fixture_requests(steps):
    for step in steps:
        args = step.get('args', {})
        request = args.get('request', {})
        if (step.get('tool') == 'platform' and args.get('operation') == 'object.perform'
                and request.get('action') in ACTIONS):
            yield request


def validate_edition(edition, steps, config, *, staged_plugins=(), inspect_dependencies=None):
    ids = []
    for request in fixture_requests(steps):
        framing = request.get('framing', {})
        if isinstance(framing, dict) and framing.get('targetRegion') == photography_region.TARGET:
            photography_region.require_policy(framing['region'], config.get('seReadback') if edition == 'se' else None)
        if request['action'] == 'capture_fixture_photo':
            ids.append(request.get('photoId'))
    if edition == 'se':
        operations = readback_steps(steps)
        if 'photography_readback' in operations or (operations and 'seReadback' not in config):
            require_readback_edition(edition)
        if ids and ('capture' not in config['seReadback'] or 'captureProvider' not in config):
            raise ValueError('SE fixture photography requires a pinned original capture provider')
        if operations:
            from .se_photography import validate_module_pins
            validate_module_pins(config['seReadback'], capture='capture_fixture_photo' in operations,
                                 staged_plugins=staged_plugins, inspect_dependencies=inspect_dependencies or {})
    if ids:
        limit = config.get('maximumPhotos')
        if type(limit) is not int or not 1 <= limit <= 32:
            raise ValueError('Declared fixture photos require photography.maximumPhotos in 1..32')
        seen = set()
        for value in ids:
            identifier = name(value)
            if identifier in seen:
                raise ValueError(f'Duplicate declared fixture photoId {identifier!r}')
            seen.add(identifier)
        if len(ids) > limit:
            raise ValueError(f'Planned fixture photos ({len(ids)}) exceed photography.maximumPhotos ({limit})')


def name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,79}', value):
        raise ValueError('Unique single-segment photography tag required')
    return value


def morph_name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9 _.-]{1,96}', value):
        raise ValueError('Invalid morph/key name')


def actor_selector(value, *, allow_player=False):
    if isinstance(value, dict) and set(value) == {'referenceTag'}:
        return {'referenceTag': name(value['referenceTag'])}
    if allow_player and isinstance(value, dict) and set(value) == {'reference','base'}:
        player = actor_spec(value)
        if player['reference'] == '0x00000014':
            return player
    raise ValueError('Photography actor requires an exact fixture tag or the player reference and pinned base for observation')


def actor_key(spec):
    selected = actor_selector(spec, allow_player=True)
    return selected.get('referenceTag') or selected['reference'] + ':' + selected['base']


def validate(operation, req):
    kind = req.get('action', req.get('observation'))
    if kind not in ACTIONS | READS: return False
    if operation != ('world.read' if kind in READS else 'object.perform'):
        raise ValueError('Wrong photography operation')
    fields = {
        'create_fixture_actor': {'action','actorBase','referenceTag','placement','scope','onUncertainCompletion'},
        'configure_fixture_actor': {'action','actor','movement','aiEnabled','aggression','combat','collisionPolicy'},
        'set_fixture_body_morphs': {'action','actor','key','values','units','otherKeys'},
        'update_fixture_body_model': {'action','actor'},
        'clear_fixture_body_morph_key': {'action','actor','key'},
        'frame_fixture_actor': {'action','actor','framing'},
        'capture_fixture_photo': {'action','actor','photoId','format','minimumWidthPixels','minimumHeightPixels',
                                 'configuration','requireActualMetadata','settleSeconds','qualityPolicy'},
        'restore_fixture_photography_state': {'action','scope','restore','leavePhysicsEnabled'},
        'fixture-actor-state': {'observation','actor'},
        'fixture-body-morphs': {'observation','actor','key','morphs'},
    }[kind]
    if set(req) != fields: raise ValueError('Unsupported/missing photography fields')
    if 'actor' in req:
        actor_selector(req['actor'], allow_player=kind in READS | {'frame_fixture_actor', 'capture_fixture_photo'})
    if 'scope' in req and req['scope'] != 'owned-disposable-profile': raise ValueError('Disposable scope required')
    if 'key' in req: morph_name(req['key'])
    if kind == 'create_fixture_actor':
        selector(req['actorBase']); name(req['referenceTag'])
        p=req['placement']
        if not isinstance(p,dict) or set(p)!={'basis','forwardGameUnits','rightGameUnits'} or p['basis']!='player-horizontal-forward':
            raise ValueError('Explicit horizontal player-relative placement required')
        bounded(p['forwardGameUnits'],100,2000);bounded(p['rightGameUnits'],-2000,2000)
        if req['onUncertainCompletion']!='stop-without-replay':raise ValueError('Uncertain creation must stop')
    if kind == 'configure_fixture_actor':
        if (req['movement']!='disabled' or req['aiEnabled'] is not True or type(req['aggression']) is not int or
            req['aggression']!=0 or req['combat']!='stopped' or req['collisionPolicy']!='preserve-enabled'):
            raise ValueError('Stationary photography preserves enabled AI/collisions and stops combat')
    if kind == 'set_fixture_body_morphs':
        values(req['values'])
        if req['units']!='dimensionless morph coefficient' or req['otherKeys']!='preserve':raise ValueError('Key-scoped morph units/policy required')
    if kind == 'fixture-body-morphs':
        names=req['morphs']
        if not isinstance(names,list) or not 1<=len(names)<=64 or len(set(names))!=len(names):raise ValueError('1..64unique morph names required')
        for v in names:morph_name(v)
    if kind == 'frame_fixture_actor':
        f=req['framing']
        keys={'targetRegion','azimuthDegrees','azimuthBasis','elevationDegrees','rollDegrees','comparisonGroup',
              'framingPolicy','includeWholeTarget','marginFraction','background','hud'}
        if isinstance(f, dict) and f.get('targetRegion') == photography_region.TARGET:
            keys.add('region')
        if not isinstance(f,dict) or set(f)!=keys:raise ValueError('Unsupported framing fields')
        if (f['targetRegion'] not in ('full-body', photography_region.TARGET) or f['azimuthBasis']!='actor-front-clockwise' or
            f['framingPolicy']!='fixed-camera-per-comparison-group' or f['includeWholeTarget'] is not True or
            f['background']!='existing-cell' or f['hud']!='hidden' or f['elevationDegrees']!=0 or f['rollDegrees']!=0):
            raise ValueError('Unsupported framing policy')
        if 'region' in f:
            photography_region.validate(f['region'])
        bounded(f['azimuthDegrees'],0,360);bounded(f['marginFraction'],.01,.3);name(f['comparisonGroup'])
    if kind == 'capture_fixture_photo':
        name(req['photoId']);c=req['configuration']
        if not isinstance(c,dict) or set(c) not in (set(), {'morphKey','expectedMorphs'}, {'morphKey','morphs'}):
            raise ValueError('Photo configuration must declare keyed expected or observed morphs, or be empty')
        if c:
            morph_name(c['morphKey'])
        if 'expectedMorphs' in c:
            values(c['expectedMorphs'])
        if 'morphs' in c:
            names=c['morphs']
            if (not isinstance(names,list) or not 1<=len(names)<=64
                    or any(not isinstance(name,str) for name in names) or len(set(names))!=len(names)):
                raise ValueError('Photo observation requires 1..64 unique morph names')
            for morph in names:morph_name(morph)
        for k in ('minimumWidthPixels','minimumHeightPixels'):
            if type(req[k]) is not int or not 1<=req[k]<=8192:raise ValueError('Bounded original image dimensions required')
        bounded(req['settleSeconds'],0,5)
        if req['format']!='png' or req['requireActualMetadata'] is not True or req['qualityPolicy']!='original-render-no-upscale':
            raise ValueError('Original measured PNG required')
    if kind == 'restore_fixture_photography_state' and (req['restore']!=['camera','hud'] or req['leavePhysicsEnabled'] is not True):
        raise ValueError('Camera/UI restoration must preserve physics')
    return True


def values(value):
    if not isinstance(value,dict) or not 1<=len(value)<=64:raise ValueError('1..64keyed morph values required')
    for k,v in value.items():morph_name(k);bounded(v,-10,10)


def configuration(value, edition='vr'):
    required = {'distanceGameUnits','maximumPhotos'}
    if not isinstance(value,dict) or not required <= set(value) <= required | {'captureProvider','seReadback'}:
        raise ValueError('Photography configuration needs distanceGameUnits and maximumPhotos')
    provider = value.get('captureProvider')
    if 'captureProvider' in value and (not isinstance(provider,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',provider)
                                       or provider in ('auto','native','providers','extensions')):
        raise ValueError('Explicit registered original PNG provider required')
    bounded(value['distanceGameUnits'],300,10000)
    if type(value['maximumPhotos']) is not int or not 1<=value['maximumPhotos']<=32:raise ValueError('1..32photos required')
    if 'seReadback' in value:
        if edition != 'se':
            raise ValueError('SE photography readback configuration requires the SE game target')
        from .se_photography import configuration as configure_se
        configure_se(value['seReadback'])
        if 'capture' in value['seReadback'] and provider is None:
            raise ValueError('Pinned SE capture requires an explicit registered captureProvider')
    elif provider is None:
        raise ValueError('Explicit registered original PNG provider required')


def enabled(b):
    from .config import P
    c=b.s.state.get('configuration',P.value).get('photography')
    configuration(c, game_edition(b))
    if not b.s.state.get('testProfile') or b.s.state.get('gameplayBootstrap',{}).get('completed') is not True:
        raise ValueError('Photography requires owned disposable profile and common gameplay readiness')
    if 'seReadback' in c:
        from .se_photography import ensure_world
        ensure_world(b, c['seReadback'])
    b.guard_world()
    return c


def game_edition(b):
    from .config import P
    state = b.s.state
    return state.get('gameEdition', state.get('configuration', P.value).get('game_edition', 'vr'))


def state(b):return b.s.state.setdefault('photography',{'actors':{},'groups':{},'photos':{},'morphKeys':{}})


def save(b):
    from .runner import atomic_json
    b.s.save();atomic_json(b.s.dir/'photography.json',copy.deepcopy(state(b)))


def before_owned_load(b):
    """Camera custody must end in its original world before dispatching a load."""
    if game_edition(b) != 'se':
        return
    photos = b.s.state.get('photography', {})
    status = photos.get('cameraStatus')
    if status not in (None, 'restored') or ('initialCamera' in photos and status != 'restored'):
        raise ValueError('SE photography must restore the owned camera before load or restart')
    if status == 'restored':
        from .se_photography import validate_camera
        b.guard_world()
        validate_camera(b.call('camera', {'action': 'get'}), False)


def enter_owned_world(b, previous, current):
    photos = b.s.state.get('photography')
    if photos is None:
        return
    invalidated = []
    for tag, actor_record in photos['actors'].items():
        if actor_record['status'] == 'created':
            actor_record.update(status='invalidated-by-load', invalidatedInWorld=current['worldGeneration'])
            invalidated.append(tag)
    for group in photos['groups'].values():
        if group['status'] == 'framed':
            group['status'] = 'retired-after-load'
    change = {'from': previous, 'to': current, 'invalidatedActorTags': invalidated}
    player = photos.pop('observedPlayer', None)
    if player is not None:
        change['previousPlayer'] = player
    for field in ('cameraStatus', 'cameraActor', 'initialCamera', 'initialUi', 'restorationReadback',
                  'ownedCameraContext', 'currentGroup'):
        photos.pop(field, None)
    photos.setdefault('ownedWorldChanges', []).append(change)
    save(b)
    b.s.log('photography-world-changed', **change)


def actor(b,spec):
    enabled(b)
    subject = actor_selector(spec, allow_player=True)
    s = state(b)
    if 'referenceTag' in subject:
        entry=s['actors'].get(subject['referenceTag'])
        if not entry or entry.get('status')!='created':raise ValueError('Tagged NPC creation unavailable or uncertain')
        ident,row,raw=anchor(b,entry['reference'])
    else:
        ident,row,raw=anchor(b,subject['reference'])
        entry=s.get('observedPlayer') or {**subject,'incarnation':ident,'status':'observed'}
        if any(entry.get(field)!=subject[field] for field in ('reference','base')):
            raise ValueError('Observed player reference or pinned base changed')
    if ident!=entry['incarnation'] or form(row.get('baseForm'))!=entry['base'] or row['loaded3D'] is not True:
        raise ValueError('Photography actor base/incarnation changed or unloaded')
    if 'reference' in subject and 'observedPlayer' not in s:
        s['observedPlayer']=entry
        save(b)
    b.guard_world();return entry,row,raw


def native(b,entry,region=None):
    edition = game_edition(b)
    if edition == 'se':
        from .se_photography import read
        policy = enabled(b).get('seReadback')
        if not policy:
            require_readback_edition(edition)
        raw = read(b, policy, entry['reference'], region=region)
        protocol = 'photography-readback/2'
    else:
        raw=b.call('photography_readback',{'actor':entry['reference'],'timeoutMs':max(1,min(3000,int(b.remaining()*1000)))})
        protocol = 'photography-readback/1'
    a=raw.get('actor',{})
    if (raw.get('protocol')!=protocol or raw.get('phase')!='skse_main_thread_task' or
        form(a.get('reference'))!=entry['reference'] or a.get('runtimeHandle')!=entry['incarnation']['runtimeHandle']):
        raise ValueError('Exact native photography measurement unavailable')
    for k in ('restrained','aiEnabled','collisionsEnabled'):
        if type(a.get(k)) is not bool:raise ValueError('Actual NPC state unavailable')
    if (raw.get('ui',{}).get('paused') is not False or raw.get('ui',{}).get('blockingMenu') is not False or
        raw.get('freezeTime') is not False):
        raise ValueError('Photography world is paused or freeze state unavailable/enabled')
    return raw


def lighting(b):
    return lighting_measurement(b.call('inspect',{'kind':'lights','scope':'scene','limit':128}))


def lighting_measurement(raw):
    items=raw.get('lights')
    if (raw.get('scope')!='scene' or raw.get('truncated') is not False or raw.get('coverage',{}).get('truncated') is not False or
        not isinstance(items,list) or len(items)>128 or type(raw.get('count')) is not int or raw['count']!=len(items)):
        raise ValueError('Complete sampled scene light configuration unavailable')
    normalized=[]
    for light in items:
        values={k:copy.deepcopy(light[k]) for k in ('name','path','type','position','diffuse','radius','fade','fadeAmount')}
        for key in ('position','diffuse'):
            if not isinstance(values[key],list) or len(values[key])!=3:raise ValueError('Native light vector unavailable')
            for value in values[key]:bounded(value,-1e9,1e9)
        for key in ('radius','fade','fadeAmount'):bounded(values[key],-1e9,1e9)
        normalized.append(values)
    normalized.sort(key=lambda v:(v['path'],v['name'],v['type'],v['position']))
    return {'sampledSceneLights':normalized,'atomicRenderSnapshot':False,'providerObservation':raw}


def measure(b,spec,region=None):
    e,row,raw=actor(b,spec);n=native(b,e,region)
    result={'reference':e['reference'],'base':e['base'],'loaded3D':row['loaded3D'],**base_state(b,e['base']),
            'movementEnabled':not n['actor']['restrained'],'aiEnabled':n['actor']['aiEnabled'],
            'collisionsEnabled':n['actor']['collisionsEnabled'],'aggression':b.pap('Actor','GetActorValue',['Aggression'],e['reference']),
            'inCombat':b.pap('Actor','IsInCombat',target=e['reference'])}
    result['race']=returned_form(b.pap('Actor','GetRace',target=e['reference']))
    actor(b,spec)
    return {'actor':result,'incarnation':copy.deepcopy(e['incarnation']),'providerObservation':raw,'nativePhotography':n,
            'cell':form(row.get('cellForm')),'lighting':lighting(b)}


def read_morphs(b,spec,key,names):
    e,_,_=actor(b,spec);out={}
    for k in names:
        v=b.pap('NiOverride','GetBodyMorph',[{'form':e['reference']},k,key]);out[k]=bounded(v,-1000000,1000000)
    actor(b,spec);return out


def observe(b,req):
    out=measure(b,req['actor'])
    if req['observation']=='fixture-body-morphs':
        out['morph']={'configuration':{'key':req['key'],'values':read_morphs(b,req['actor'],req['key'],req['morphs'])}}
    return out


def create(b,req):
    enabled(b)
    from .config import P
    if selector(req['actorBase']) not in [selector(v) for v in P.value.get('fixture_actor_base_allowlist',[])]:
        raise ValueError('NPC base not explicitly allowed by operator')
    records=state(b)['actors'];tag=req['referenceTag']
    if tag in records or len(records)>=16:raise ValueError('NPC tag already attempted or16actor bound reached; no replay')
    base=form(b.resolve(req['actorBase']))
    # Resolve and verify NPC base before the durable mutation intent.
    rows=b.call('inspect',{'kind':'refs','formId':base}).get('refs',[])
    if len(rows)!=1 or rows[0].get('formType') not in ('NPC_','NPC'):raise ValueError('Resolved fixture base is not NPC')
    players=b.call('inspect',{'kind':'refs','formId':'0x14'}).get('refs',[])
    if len(players)!=1:raise ValueError('Exact player reference unavailable')
    p=players[0];pos=p.get('position');angles=p.get('rotation')
    if not isinstance(pos,list) or len(pos)!=3 or not isinstance(angles,list) or len(angles)!=3:
        raise ValueError('Actual player position/heading unavailable')
    for v in pos+angles:bounded(v,-1e7,1e7)
    heading=angles[2];placement=req['placement'];forward=placement['forwardGameUnits'];right=placement['rightGameUnits']
    destination=[pos[0]+math.sin(heading)*forward+math.cos(heading)*right,
                 pos[1]+math.cos(heading)*forward-math.sin(heading)*right,pos[2]]
    records[tag]={'status':'creating','base':base,'actorBase':copy.deepcopy(req['actorBase']),
                  'destination':destination,'createdAt':time.time()};save(b)
    try:
        ref=returned_form(b.pap('ObjectReference','PlaceAtMe',[{'form':base},1,False,False],'0x14'))
        if int(ref,16)>>24!=0xff or any(e.get('reference')==ref and e['status']!='invalidated-by-load'
                                      for e in records.values()):
            raise ValueError('New distinct dynamic NPC not returned')
        records[tag]['reference']=ref;save(b)
        b.pap('ObjectReference','MoveTo',[{'form':'0x14'},destination[0]-pos[0],destination[1]-pos[1],0.,False],ref)
        b.pap('ObjectReference','SetAngle',[0.,0.,math.degrees(heading)],ref)
        while True:
            ident,row,raw=anchor(b,ref)
            if form(row.get('baseForm'))!=base:raise ValueError('Created NPC has wrong base')
            if row['loaded3D'] is True:break
            b.pause(.1)
        records[tag].update(status='created',incarnation=ident);save(b)
        return {'fixture':{'actor':{'created':True}},'actor':{'reference':ref,'base':base},'providerObservation':raw}
    except Exception as error:
        records[tag].update(status='uncertain',reason=str(error));save(b);raise


def same_pose(a,b):
    for key in ('position','angles'):
        x,y=a.get(key),b.get(key)
        if not isinstance(x,list) or not isinstance(y,list) or len(x)!=3 or len(y)!=3:return False
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in x+y):return False
        if any(abs(v-w)>1e-4 for v,w in zip(x,y)):return False
    return True


def in_frame(n,margin):
    points=n.get('camera',{}).get('projectedBoundCorners')
    if not isinstance(points,list) or len(points)!=8:raise ValueError('Measured whole-bound projection unavailable')
    for p in points:
        uv=p.get('uvDepth')
        if p.get('projected') is not True or not isinstance(uv,list) or len(uv)!=3:return False
        for v in uv:bounded(v,-1e12,1e12)
        if not margin<=uv[0]<=1-margin or not margin<=uv[1]<=1-margin or uv[2]<=0:return False
    return True


def camera_signature(n):
    c=n.get('camera',{})
    required={'world','worldToCam','frustum','eyeFrustums','viewport'}
    if not required<=set(c):raise ValueError('Actual camera/projection unavailable')
    return {k:copy.deepcopy(c[k]) for k in sorted(required)}


def close_numbers(a,b,tolerance=1e-4):
    if type(a)!=type(b) and not (type(a) in (float,int) and type(b) in (float,int)):return False
    if isinstance(a,dict):return a.keys()==b.keys() and all(close_numbers(a[k],b[k],tolerance) for k in a)
    if isinstance(a,list):return len(a)==len(b) and all(close_numbers(x,y,tolerance) for x,y in zip(a,b))
    if type(a) in (int,float):return math.isfinite(a) and math.isfinite(b) and abs(a-b)<=tolerance
    return a==b


def frame(b,req):
    from . import se_photography, photography_pose
    c=enabled(b);s=state(b);f=req['framing'];group=f['comparisonGroup']
    status = s.get('cameraStatus')
    policy = c.get('seReadback')
    region = f.get('region')
    previous = s['groups'].get(group)
    if previous and previous.get('status') == 'retired-after-load':
        raise ValueError('Photography comparison group belongs to a previous world; declare a new group')
    if region:
        photography_region.require_policy(region, policy)
    if status not in (None, 'enabled', 'restored') or (status is None and 'initialCamera' in s):
        raise ValueError('Photography camera transition was not verified')
    if status == 'restored':
        if not policy:
            raise ValueError('Photography camera reacquisition requires the SE engine backend')
        se_photography.validate_camera(s.get('restorationReadback'), False)
    e,_,_=actor(b,req['actor']);n=native(b,e,region)
    subject_key = actor_key(req['actor'])
    initial_pose = se_photography.pose(b, policy, e) if policy else None
    if region:
        photography_region.require_pose(n, region, initial_pose, policy['pose']['translationTolerance'])
    if previous and (previous.get('status')!='framed' or previous['actorTag']!=subject_key
                     or previous['framing']!=f or not same_pose(previous['actor'],n['actor'])):
        raise ValueError('Comparison group/actor pose changed; never reframe a changed variant')
    if previous and policy and not photography_pose.matches(previous.get('pose'), initial_pose, policy['pose']):
        raise ValueError('Sampled skeleton pose differs from the comparison baseline')
    acquiring = status != 'enabled'
    if acquiring:
        prior=b.call('camera',{'action':'get'})
        context = None
        if policy:
            se_photography.validate_camera(prior, False)
            context = (s.get('ownedCameraContext') if status == 'restored'
                       else b.s.state['sePhotographyAdmission']['context'])
            se_photography.validate_owned_camera(b, policy, context)
        elif prior.get('freeCam') is not False or prior.get('freeCamBackend')!='vr-state':
            raise ValueError('Known normal VR camera required')
        else:
            b.guard_world()
        s.pop('currentGroup', None)
        s.pop('restorationReadback', None)
        s['ownedCameraContext'] = copy.deepcopy(context)
        s['cameraActor']=actor_selector(req['actor'],allow_player=True)
        s['initialCamera']=copy.deepcopy(prior);s['initialUi']=copy.deepcopy(n['ui']);s['cameraStatus']='enabling';save(b)
        b.call('camera',{'action':'freecam','on':True})
    current=b.call('camera',{'action':'get'})
    if policy:
        se_photography.validate_camera(current, True)
        if not acquiring:
            se_photography.validate_owned_camera(b, policy, s.get('ownedCameraContext'))
    elif current.get('freeCam') is not True or current.get('freeCamOwned') is not True:
        raise ValueError('Owned VR free camera unavailable')
    b.guard_world()
    if acquiring:
        s['cameraStatus'] = 'enabled'
    s.pop('currentGroup', None)
    if previous:
        command=previous['command']
    else:
        centre = photography_region.centre(n, region) if region else n['actor']['bound']['center']
        angle = n['actor']['angles'][2] + math.radians(f['azimuthDegrees'])
        distance = region['distanceGameUnits'] if region else c['distanceGameUnits']
        command={'action':'drive','x':centre[0]+math.sin(angle)*distance,'y':centre[1]+math.cos(angle)*distance,
                 'z':centre[2],'pitch':0.,'yaw':(angle+math.pi)%(2*math.pi)}
        s['groups'][group]={'status':'driving','command':command,'actorTag':subject_key,
                            'framing':copy.deepcopy(f),'actor':copy.deepcopy(n['actor'])}
    save(b)
    b.call('camera',command)  # Once per requested framing; never retry a timeout.
    b.pause(.2);now=native(b,e,region);observed=b.call('camera',{'action':'get'})
    if policy:
        se_photography.validate_camera(observed, True)
    if observed.get('freeCamOwned') is not True or observed.get('camAngles')!='freeCameraState':raise ValueError('Native owned camera readback unavailable')
    for k,native_key in (('x','camX'),('y','camY'),('z','camZ'),('pitch','camPitch'),('yaw','camYaw')):
        if abs(bounded(observed.get(native_key),-1e7,1e7)-command[k])>1e-3:raise ValueError('Camera drive did not match readback')
    if not same_pose(n['actor'],now['actor']) or (not region and not in_frame(now,f['marginFraction'])):
        raise ValueError('Actor moved or measured whole bound outside fixed frame')
    region_evidence = None
    if region:
        baseline = previous['regionBaseline'] if previous else None
        region_evidence = photography_region.measure(now, region, f['marginFraction'], baseline)
    signature=camera_signature(now)
    if previous and not close_numbers(signature,previous['signature']):raise ValueError('Paired camera/projection differs from baseline')
    lights=lighting(b)
    if previous and not close_numbers(lights['sampledSceneLights'],previous['lighting']['sampledSceneLights']):
        raise ValueError('Paired sampled light configuration changed')
    if policy:
        current_pose = se_photography.pose(b, policy, e)
        if region:
            photography_region.require_pose(now, region, current_pose, policy['pose']['translationTolerance'])
        if not photography_pose.matches(initial_pose, current_pose, policy['pose']):
            raise ValueError('Sampled skeleton pose changed during framing')
        if previous and not photography_pose.matches(previous['pose'], current_pose, policy['pose']):
            raise ValueError('Sampled skeleton pose differs from the comparison baseline')
    actor(b,req['actor'])
    framed=s['groups'][group]
    if policy:
        framed.setdefault('pose', current_pose)
        framed['lastFramingPose'] = current_pose
    framed.update(status='framed',readback=now)
    if not previous:
        framed.update(signature=signature,lighting=lights)
        if region_evidence is not None:
            framed['regionBaseline'] = region_evidence
    s['currentGroup']=group;save(b)
    if policy:
        b.s.log('photography-frame-ready', group=group, actor=actor_selector(req['actor'], allow_player=True),
                incarnation=e['incarnation'], command=command, readbackSha256=digest(now), pose=current_pose,
                lightsSha256=digest(lights['sampledSceneLights']))
    result = {'camera': {'framing': {'completed': True}, 'target': {'inFrame': True}}, 'nativePhotography': now,
              'projectionBasis': 'primary-camera enclosing bound; rendered provider alignment requires live qualification'}
    if region_evidence is not None:
        result['regionEvidence'] = region_evidence
        result['projectionBasis'] = 'native SE projection of the padded bone segment bounds'
    return result


def photo(b,req):
    from . import capture_artifact, capture_events, photography_pose, se_photography
    c=enabled(b);s=state(b);photo_id=req['photoId']
    if s.get('cameraStatus') != 'enabled':
        raise ValueError('Photography requires a verified active camera')
    if c.get('seReadback') and 'capture' not in c['seReadback']:
        raise ValueError('SE fixture photography requires a pinned original capture provider')
    if photo_id in s['photos'] or len(s['photos'])>=c['maximumPhotos']:raise ValueError('Photo already attempted or limit reached; no replay')
    group=s['groups'].get(s.get('currentGroup'))
    subject_key=actor_key(req['actor'])
    if not group or group.get('status')!='framed' or group['actorTag']!=subject_key:raise ValueError('Exact actor framing unavailable')
    region = group['framing'].get('region')
    margin = group['framing']['marginFraction']
    if region and (req['minimumWidthPixels'] > region['imageWidthPixels']
                   or req['minimumHeightPixels'] > region['imageHeightPixels']):
        raise ValueError('Declared regional raster is smaller than the original PNG requirement')
    b.pause(req['settleSeconds']);before=measure(b,req['actor'],region);n=before['nativePhotography']
    declared=req['configuration'];key=declared.get('morphKey');expected=declared.get('expectedMorphs')
    names=list(expected) if expected is not None else declared.get('morphs', [])
    measured=read_morphs(b,req['actor'],key,names) if names else {}
    if expected is not None and not close_numbers(expected,measured,1e-6):
        raise ValueError('Actual morph configuration differs')
    if (not same_pose(n['actor'],group['actor']) or not close_numbers(camera_signature(n),group['signature']) or
        (not region and not in_frame(n,margin))):raise ValueError('Fixed camera/actor framing changed')
    regional_evidence = None
    if region:
        regional_evidence = {'before': photography_region.measure(n, region, margin, group['regionBaseline'])}
    if not close_numbers(before['lighting']['sampledSceneLights'],group['lighting']['sampledSceneLights']):
        raise ValueError('Sampled scene light configuration changed before capture')
    policy=c.get('seReadback');pose_before=None
    if policy:
        e,_,_=actor(b,req['actor'])
        pose_before=se_photography.pose(b,policy,e)
        if region:
            photography_region.require_pose(n, region, pose_before, policy['pose']['translationTolerance'])
        if not photography_pose.matches(group.get('pose'),pose_before,policy['pose']):
            raise ValueError('Sampled skeleton pose differs from the framed baseline before capture')
        se_photography.capture_binding(b,policy,c['captureProvider'])
        se_photography.validate_camera(b.call('camera',{'action':'get'}),True)
        se_photography.validate_owned_camera(b,policy,s.get('ownedCameraContext'))
    entry={'status':'capture_requested','actorTag':subject_key,'actorSelector':actor_selector(req['actor'],allow_player=True),'group':s['currentGroup'],
           'morphKey':key,'morphs':measured,'before':before,'at':time.time(),
           'runId':b.s.state['id'],'gameIdentity':copy.deepcopy(b.s.state.get('game')),
           'profile':b.s.state.get('profile'),'testProfileName':b.s.state.get('testProfileName')}
    if pose_before is not None:entry['poseBefore']=pose_before
    if regional_evidence is not None:entry['regionEvidence']=regional_evidence
    s['photos'][photo_id]=entry;save(b)
    folder=b.s.dir/'photography-artifacts';folder.mkdir(exist_ok=True)
    intent = None
    try:
        expected_file=folder/'photography'/'original'/(photo_id+'.png')
        capture_artifact.prepare_output(expected_file,folder)
        capture_artifact.prepare_output(expected_file.with_suffix('.json'),folder)
        capture_args={'kind':c['captureProvider'],'allowNative':False,'excludeUi':True,
            'checkpointId':photo_id,'recording':'photography','variant':'original','outDir':str(folder.resolve()),
            'resolveRealPath':True}
        if policy:
            intent = capture_events.begin(b, photo_id, before['cell'])
            entry['captureIntent'] = intent
            save(b)
            capture_args.update(runId=intent['runId'],requireProviderEvent=True)
        capture_args['timeoutMs']=max(1,min(8000,int(b.remaining()*1000)))
        if intent is not None:
            b.s.log('photography-capture-intent', photoId=photo_id, group=entry['group'],
                    intent=intent, request=capture_args)
        receipt=b.call('capture',capture_args)
        entry['receipt']=receipt;save(b)
        if intent is not None:
            entry['captureWindow']=capture_events.finish(b,intent)
            save(b)
            b.s.log('photography-capture-events', photoId=photo_id, window=entry['captureWindow'])
        if (receipt.get('ok') is not True or receipt.get('provider')!=c['captureProvider'] or receipt.get('uiExcluded') is not True or
            receipt.get('inconclusive') is not False or receipt.get('degraded') or receipt.get('sceneMismatch') is not False):
            raise ValueError('Original UI-excluded provider capture unavailable/degraded')
        file=expected_file
        reported = receipt.get('path')
        if type(reported) is not str or not Path(reported).is_absolute() or Path(reported).resolve()!=file.resolve():
            raise ValueError('Provider returned a different capture path')
        data=capture_artifact.read(file,folder)
        entry.update(image=str(file),sha256=hashlib.sha256(data).hexdigest(),bytes=len(data));save(b)
        from .assisted_capture import image_info
        info=image_info(data)
        if info['format']!='png' or info['width']<req['minimumWidthPixels'] or info['height']<req['minimumHeightPixels']:raise ValueError('Original image resolution below request')
        if region:
            photography_region.require_original(info, region)
        if intent is not None:
            se_photography.validate_capture_receipt(receipt,photo_id,len(data),info)
            entry['rendererEvidence']=capture_events.verify(intent,entry['captureWindow'],receipt,info)
        after=measure(b,req['actor'],region);final=read_morphs(b,req['actor'],key,names) if names else {};now=after['nativePhotography']
        if names:entry['morphsAfter']=final
        if (not close_numbers(final,measured,1e-6) or not same_pose(n['actor'],now['actor']) or
            not close_numbers(camera_signature(now),group['signature']) or (not region and not in_frame(now,margin))):
            raise ValueError('Configuration/camera/actor changed across capture')
        if region:
            regional_evidence['after'] = photography_region.measure(now, region, margin, group['regionBaseline'])
            regional_evidence['acrossCaptureDriftPixels'] = photography_region.compare(
                regional_evidence['after'], regional_evidence['before'], region)
        if after['cell']!=before['cell'] or not close_numbers(after['lighting']['sampledSceneLights'],before['lighting']['sampledSceneLights']):
            raise ValueError('Cell or sampled scene light configuration changed across capture')
        if policy:
            pose_after=se_photography.pose(b,policy,e)
            entry['poseAfter']=pose_after
            if region:
                photography_region.require_pose(now, region, pose_after, policy['pose']['translationTolerance'])
            if (not photography_pose.matches(pose_before,pose_after,policy['pose'])
                    or not photography_pose.matches(group['pose'],pose_after,policy['pose'])):
                raise ValueError('Sampled skeleton pose changed across capture')
            se_photography.capture_binding(b,policy,c['captureProvider'])
            se_photography.validate_camera(b.call('camera',{'action':'get'}),True)
        # Pair resolution is observed, not requested or resampled.
        peers=[v for v in s['photos'].values() if v is not entry and v.get('status')=='verified' and v['group']==entry['group']]
        if peers and any(p['imageInfo']!=info for p in peers):raise ValueError('Paired original resolution differs')
        entry.update(status='verified',image=str(file),imageInfo=info,sha256=hashlib.sha256(data).hexdigest(),after=after,
                     finishedAt=time.time(),renderedContentVerified=False,atomicRenderSnapshot=False)
        from .runner import atomic_json
        metadata=b.s.dir/('photo-'+photo_id+'.json');atomic_json(metadata,entry)
        entry['metadataName']=metadata.name;entry['metadataSha256']=hashlib.sha256(metadata.read_bytes()).hexdigest();save(b)
        if intent is not None:
            b.s.log('photography-capture-verified', photoId=photo_id, group=entry['group'],
                    metadataSha256=entry['metadataSha256'], imageSha256=entry['sha256'])
        config_evidence = {'matchesReadback': True} if expected is not None else {
            'observed': bool(names), **({'stableAcrossCapture': True} if names else {})}
        return {'photo':{'saved':True,'decoded':True,'configuration':config_evidence,
                         'camera':{'matchesReadback':True},'target':{'inFrame':True},'hud':{'hidden':True}},
                'artifact':copy.deepcopy(entry)}
    except Exception as error:
        if intent is not None and 'receipt' not in entry:
            try:
                entry['captureWindow']=capture_events.finish(b,intent)
            except (OSError, RuntimeError, ValueError) as observation_error:
                entry['captureObservationError']=str(observation_error)
        entry.update(status='unavailable_or_uncertain',reason=str(error));save(b);raise


def perform(b,req):
    action=req['action'];enabled(b)
    if action=='create_fixture_actor':return create(b,req)
    if action=='frame_fixture_actor':return frame(b,req)
    if action=='capture_fixture_photo':return photo(b,req)
    if action=='restore_fixture_photography_state':return restore(b)
    actor_selector(req['actor'])
    mutations=state(b).setdefault('mutations',[])
    if any(v['status']!='completed' for v in mutations):raise ValueError('Prior NPC mutation uncertain; never replay or continue')
    intent={'status':'started','request':copy.deepcopy(req),'at':time.time()}
    mutations.append(intent);save(b)
    try:
        result=mutate_actor(b,req)
        intent['status']='completed';save(b);return result
    except Exception as error:
        intent.update(status='uncertain',reason=str(error));save(b);raise


def mutate_actor(b,req):
    action=req['action']
    e,_,_=actor(b,req['actor']);ref=e['reference']
    if action=='configure_fixture_actor':
        initial=measure(b,req['actor'])
        if initial['actor']['aiEnabled'] is not True or initial['actor']['collisionsEnabled'] is not True:
            raise ValueError('Fixture requires already enabled AI/collisions; no disable/enable workaround')
        b.pap('Actor','SetRestrained',[True],ref);b.pap('Actor','SetActorValue',['Aggression',0.],ref);b.pap('Actor','StopCombat',target=ref)
        final=measure(b,req['actor']);a=final['actor']
        if a['movementEnabled'] is not False or a['aiEnabled'] is not True or a['collisionsEnabled'] is not True or a['aggression']!=0 or a['inCombat'] is not False:
            raise ValueError('Actual stationary NPC state did not match')
        return {'fixture':{'actor':{'prepared':True}},**final}
    records=state(b)['morphKeys'];key=req.get('key')
    if action=='set_fixture_body_morphs':
        token=req['actor']['referenceTag']+':'+key
        if token not in records:
            old=read_morphs(b,req['actor'],key,list(req['values']))
            if any(v!=0 for v in old.values()):raise ValueError('Requested morph key already contains values; not owned')
            records[token]={'actor':copy.deepcopy(req['actor']),'key':key,'morphs':list(req['values']),'status':'owned'};save(b)
        if records[token]['morphs']!=list(req['values']) or records[token]['status']!='owned':raise ValueError('Owned morph names/key changed')
        for k,v in req['values'].items():b.pap('NiOverride','SetBodyMorph',[{'form':ref},k,key,float(v)])
        actual=read_morphs(b,req['actor'],key,list(req['values']))
        if not close_numbers(actual,req['values'],1e-6):raise ValueError('Actual keyed morph values differ')
    elif action=='clear_fixture_body_morph_key':
        token=req['actor']['referenceTag']+':'+key;r=records.get(token)
        if not r or r['status']!='owned':raise ValueError('Cannot clear a key not owned by this attempt')
        r['status']='clearing';save(b)
        b.pap('NiOverride','ClearBodyMorphKeys',[{'form':ref},key])
        actual=read_morphs(b,req['actor'],key,r['morphs'])
        if any(v!=0 for v in actual.values()):raise ValueError('Own key did not clear')
        r['status']='cleared';save(b)
    else:b.pap('NiOverride','UpdateModelWeight',[{'form':ref}])
    actor(b,req['actor']);return {'action':{'completed':True}}


def restore(b):
    s=state(b)
    if 'initialCamera' not in s:raise ValueError('Photography camera restoration has no prior state')
    if s.get('cameraStatus') not in ('enabled', 'enabling'):
        raise ValueError('Photography camera cannot repeat restoration or restore an inactive camera')
    is_se = game_edition(b) == 'se'
    if is_se:
        from . import se_photography
        policy = enabled(b).get('seReadback')
        if not policy:
            require_readback_edition('se')
    current=b.call('camera',{'action':'get'})
    if current.get('freeCam') is not True or current.get('freeCamOwned') is not True:raise ValueError('Owned camera changed; do not restore another owner')
    if is_se:
        se_photography.validate_camera(current,True)
        se_photography.validate_owned_camera(b,policy,s.get('ownedCameraContext'))
    else:
        b.guard_world()
    s.pop('currentGroup', None)
    s['cameraStatus']='restoring';save(b);b.call('camera',{'action':'freecam','on':False})
    final=b.call('camera',{'action':'get'})
    if is_se:
        se_photography.validate_camera(final,False)
        if final.get('pov')!=s['initialCamera']['pov']:raise ValueError('SE photography did not restore the prior point of view')
    if final.get('freeCam') is not False or final.get('stateId')!=s['initialCamera']['stateId']:raise ValueError('Normal camera restoration failed')
    if 'cameraActor' in s:
        restore_actor,_,_=actor(b,s['cameraActor'])
    else:
        restore_actor=next((v for v in s['actors'].values() if v.get('status')=='created'),None)
        if not restore_actor:raise ValueError('No exact native actor for UI restoration readback')
    observed=native(b,restore_actor)
    if observed['ui']!=s['initialUi']:raise ValueError('UI state changed; photography does not toggle HUD/time/physics')
    if is_se:
        se_photography.validate_owned_camera(b,policy,s.get('ownedCameraContext'))
    else:
        b.guard_world()
    s.setdefault('cameraRestorations', []).append({
        'initialCamera': copy.deepcopy(s['initialCamera']), 'initialUi': copy.deepcopy(s['initialUi']),
        'cameraActor': copy.deepcopy(s.get('cameraActor')), 'context': copy.deepcopy(s.get('ownedCameraContext')),
        'restorationReadback': copy.deepcopy(final),
    })
    s['cameraStatus']='restored';s['restorationReadback']=final;save(b)
    return {'camera':{'restored':True},'hud':{'restored':True}}


def cleanup(session):
    """Best-effort owned camera cleanup before game exit; file restoration still runs."""
    s=session.state.get('photography')
    if not s or 'initialCamera' not in s or s.get('cameraStatus') in ('restored','restoring'):return
    from .platform import Backend
    b=Backend(session,time.monotonic()+10)
    try:restore(b)
    except Exception as error:
        s['cleanupError']=str(error);session.save()
        session.log('photography-camera-cleanup-unavailable',error=str(error),gameExitAndFileRestorationStillRequired=True)


def collect(session,copy_file):
    s=session.state.get('photography')
    if s is None:return
    from .photo_index import write
    write(session)
    copy_file(session.dir/'photography-index.json','photography-index.json','photography-index',required=True)
    copy_file(session.dir/'photography-contact-sheet.png','photography-contact-sheet.png','photography-derived-preview',required=True)
    copy_file(session.dir/'photography.json','photography.json','photography-accounting',required=True)
    for photo_id,entry in s['photos'].items():
        name(photo_id)
        if 'image' in entry:
            image=Path(entry['image']);expected=session.dir/'photography-artifacts/photography/original'/(photo_id+'.png')
            if image.resolve()!=expected.resolve() or image.is_symlink():raise ValueError('Photo evidence path changed')
            result=copy_file(image,'photo-'+photo_id+'.png','photography-original',required=True)
            if result and result['sha256']!=entry['sha256']:raise ValueError('Photo evidence hash changed')
        if 'metadataName' in entry:
            expected='photo-'+photo_id+'.json'
            if entry['metadataName']!=expected:raise ValueError('Photo metadata name changed')
            result=copy_file(session.dir/expected,expected,'photography-metadata',required=True)
            if result and result['sha256']!=entry['metadataSha256']:raise ValueError('Photo metadata hash changed')
