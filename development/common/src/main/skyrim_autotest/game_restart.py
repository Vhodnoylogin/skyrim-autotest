"""One bounded game-only restart; MO2, VR and the owned profile stay in place."""
import copy
from pathlib import Path
import time

from .numeric import bounded_window, finite


def expected_restart(state, now):
    """Guardian exception requires durable owned identity and a <=180s window."""
    value=state.get('gameRestartTransition',{})
    if type(value) is not dict:
        return False
    start, end = value.get('startedAt'), value.get('expiresAt')
    before=value.get('beforeGame')
    return (value.get('completed') is False and value.get('stage') in ('stopping','launching','loading') and
            bounded_window(start, end, 180) and finite(now) and start <= now < end and
            state.get('configuration',{}).get('allow_owned_save_load') is True and
            not state.get('phase','').startswith('stop-and-restore') and
            any(p.get('role')=='game' and p.get('identity')==before for p in state.get('owned',[])))


def settle_owned_loaders(backend):
    """Wait for the old launch chain, closing only already owned SKSE identities."""
    from . import native
    from .process_names import GAME_NAMES
    b, s = backend, backend.s
    from .editions import target
    loader = target(s.state.get('configuration', {}))['loader'].lower()
    allowed = [p['identity'] for p in s.state['owned'] if p['role'] in ('game', 'loader')]
    def residuals():
        rows = []
        for process in native.processes():
            if process['name'].lower() not in GAME_NAMES: continue
            ident = native.identity(process['pid'])
            rows.append(dict(process, identity=ident, owned=ident is not None and ident in allowed))
        s.log('owned-game-restart-residuals', processes=rows)
        if any(row['identity'] is not None and
               (not row['owned'] or row['name'].lower() != loader or
                Path(row['identity']['path']).name.lower() != loader) for row in rows):
            raise ValueError('Foreign or unexpected game/loader blocks restart launch')
        return rows
    rows = residuals()
    # A launcher often survives its child for a short interval. An enum entry
    # alone must not be mistaken for a new foreign launch or a restart failure.
    finish = min(time.monotonic()+8, b.end)
    while rows and time.monotonic() < finish:
        b.pause(.2)
        rows = residuals()
    if any(row['identity'] is None for row in rows):
        raise ValueError('Unidentified game/loader persisted after bounded resampling; no relaunch')
    for row in rows:
        result = native.close(row['identity'])
        s.log('owned-game-restart-loader-close', identity=row['identity'], result=result)
    finish = min(time.monotonic()+3, b.end)
    while rows and time.monotonic() < finish:
        b.pause(.2)
        rows = residuals()
    if any(row['identity'] is None for row in rows):
        raise ValueError('Unidentified game/loader during loader shutdown; no termination or relaunch')
    for row in rows:
        s.log('owned-game-restart-loader-forced-stop', identity=row['identity'])
        native.terminate(row['identity'])  # native rechecks creation time on its handle
    finish = min(time.monotonic()+4, b.end)
    while rows and time.monotonic() < finish:
        b.pause(.1)
        rows = residuals()
    if rows: raise ValueError('Exact owned loader did not stop; refusing restart launch')


def start(backend,before_launch=None):
    from . import bridge_vfs, devbench_startup, launch_lineage, launch_receipts, launch_vfs, native
    from .editions import target
    from .process_names import GAME_NAMES
    from .transport import request
    b,s,state=backend,backend.s,backend.s.state
    from .restart_budget import next_slot, update
    if state.get('configuration',{}).get('allow_owned_save_load') is not True:
        raise ValueError('Owned restart is not enabled')
    before=copy.deepcopy(state.get('game'))
    owned=[p['identity'] for p in state.get('owned',[]) if p['role']=='game']
    if before not in owned or not native.alive(before):
        raise ValueError('Restart requires the exact live owned game identity')
    if state.get('gameRestartTransition',{}).get('completed') is False:
        raise ValueError('Incomplete restart cannot be replayed')
    ordinal, slot = next_slot(state)
    selected = target(state['configuration'])
    se = selected['edition'] == 'se'
    candidates = [Path(path) for path in state['configuration'].get('devbench_runtime_files', [])]
    if not candidates and state['configuration'].get('bridge_environment'):
        from .editions import runtime_candidates
        candidates = runtime_candidates(state['configuration'])
    if not candidates:
        raise ValueError('Restart requires explicit DevBench runtime paths')
    for process in native.processes():
        if process['name'].lower() in GAME_NAMES:
            current=native.identity(process['pid'])
            if current not in [p['identity'] for p in state['owned'] if p['role'] in ('game','loader')]:
                raise ValueError('Foreign game/loader blocks owned restart')
    token=Path(state['configuration']['bridge_token']).read_text().strip()
    port=state['configuration'].get('bridge_port',8930)
    requires_vfs = launch_vfs.required(state['configuration'])
    vfs_count = len(launch_vfs.plan(state)) if requires_vfs else 0
    def bridge_ready():
        ping=request(port,'ping',token=token,timeout=min(3,b.remaining()))
        if (ping.get('profile')!=state['testProfileName'] or ping.get('game')!=selected['bridgeGame'] or
                Path(ping.get('modsPath','')).resolve()!=Path(state['configuration']['mods']).resolve()):
            raise ValueError('MO2 instance/profile changed before game restart')
        reply = request(port, 'session', token=token, timeout=min(3, b.remaining()))
        launch_lineage.require_dispatch_capabilities(reply)
        if vfs_count and not state['configuration'].get('bridge_environment'):
            bridge_vfs.require_capability(reply.get('capabilities'), count=vfs_count)
        bridge = {'session': reply, 'ping': ping}
        return bridge, launch_lineage.restart_origin(state, ordinal, before, bridge, native=native)

    bridge_ready()
    duration=min(179.,b.remaining())
    state['gameRestartTransition']={'completed':False,'stage':'stopping','beforeGame':before,
                                    'startedAt':time.time(),'expiresAt':time.time()+duration,
                                    'ordinal':ordinal,'plannedStep':slot}
    state.setdefault('gameRestartHistory', []).append(copy.deepcopy(state['gameRestartTransition']))
    state['ownedGameRestartCount']=ordinal
    s.save()
    if s.collect(segment='before-restart-'+str(state['ownedGameRestartCount'])) is False:
        raise ValueError('Evidence collection incomplete before restart; no exit or relaunch')
    bridge_ready()
    if not native.alive(before):
        raise ValueError('Certified Skyrim game exited before the requested restart')
    s.log('owned-game-restart-stop',identity=before,mutationPolicy='one qqq request; exact-owned fallback termination only')
    try:b.call('console',{'action':'exec','command':'qqq'})
    except (OSError,RuntimeError) as error:s.log('owned-game-exit-response',error=str(error))
    finish=min(time.monotonic()+12,b.end)
    while native.alive(before) and time.monotonic()<finish:b.pause(.2)
    if native.alive(before):
        s.log('owned-game-restart-forced-stop',identity=before)
        native.terminate(before)
    finish=min(time.monotonic()+4,b.end)
    while native.alive(before) and time.monotonic()<finish:b.pause(.1)
    if native.alive(before):raise ValueError('Exact owned game did not stop; no relaunch')
    s.observe_game_exit('before-owned-restart-launch')
    settle_owned_loaders(b)
    if state.get('environmentLease'):
        from . import bridge_environment, bridge_run
        bridge_run.checkpoint_after_exit(s, token, b.remaining())
        bridge_environment.verify(state, token, request, b.remaining())
    if before_launch is not None:
        bridge_ready()
        b.remaining()
        before_launch()
        b.remaining()
    bridge, prior = bridge_ready()
    retained = request(port, 'procs', token=token, timeout=min(3, b.remaining()))
    closed = launch_lineage.closed_restart_origin(prior, retained)
    bridge, prior = bridge_ready()
    inventory = native.processes()
    if not isinstance(inventory, list) or not inventory or any(row['name'].lower() in GAME_NAMES for row in inventory):
        raise ValueError('Complete idle game inventory unavailable before restart dispatch')
    context = prior['context']
    correlation = launch_receipts.reserve(state['id'], bridge['session'], prior['manager'], state['testProfileName'])
    if any(context[k] != correlation[k] for k in ('serverBootId','instanceId','profile')):
        raise ValueError('Restart target changed before reservation')
    body = launch_receipts.run_body(state, correlation)
    timeout = min(30, b.remaining())
    with s.lock:
        at = time.time()
        dispatch = {'outcome': 'unknown', 'ordinal': ordinal, 'at': at, 'correlation': correlation,
                    'prelaunchTargetRequired': True}
        if requires_vfs:
            dispatch['prelaunchVfsRequired'] = True
        update(state, stage='launching', launchPhase=state.get('phase'), launchPhaseDeadline=state.get('deadline'),
               previousLaunchKey=prior['key'], previousClosed=closed, skseDispatch=dispatch)
        if se and 'seStartupAdmission' in state:
            update(state, beforeMainMenuAdmission=state.pop('seStartupAdmission'))
        state.pop('port', None)
        state.pop('game', None)
        state['launchIntents']['game'] = {'at': at, 'directory': state['configuration']['game']}
        s.save()
    s.log('owned-game-restart-dispatch-reserved', dispatch=copy.deepcopy(dispatch), plannedStep=slot,
          beforeGame=before, previousLaunchKey=prior['key'])
    def send(limit):
        return request(port, 'run', body, token=token, timeout=limit)
    launch, outcome = launch_receipts.send_once(s, send, timeout, token, correlation, b.end,
                                               bridge=bridge, request=request, native=native)
    s.log('owned-game-restart-launch',result=launch)
    with s.lock:
        update(state, skseDispatch=dict(dispatch, outcome=outcome))
        s.save()
    if not launch.get('started') or launch.get('applied') is False:
        raise ValueError('MO2 did not start owned restart SKSE')
    launch_lineage.record(s, launch, bridge, prior['manager'], native=native, restart=True)
    admission = devbench_startup.Admission(s, candidates, selected,
                                          request=request, native=native, deadline=b.end)
    while True:
        b.remaining();s.discover()
        if not state.get('game'):
            game = launch_lineage.observe(s, token, b.end, request=request, native=native, restart=True)
            if game is not None:
                s.observe_game_exit('bridge-certified-restart-before-devbench')
        accepted = admission.poll()
        if accepted is not None and accepted['game'] != before:
            game = accepted['game']
            state.update(game=game, port=accepted['port'])
            update(state, stage='loading', afterGame=game, devbenchStartup=accepted['evidence'])
            from . import skse_logs
            skse_logs.observe(s)
            s.save()
            s.log('devbench-startup-admitted', restartOrdinal=ordinal, game=game, port=accepted['port'],
                  evidence=accepted['evidence'], gameplayReady=False)
            if 'devbenchFeatures' in state:
                from .api_contract import discover
                discover(s, timeout=min(3, b.remaining()))
                s.save()
            if se:
                from .owned_saves import BoundSession
                from .se_startup import wait_main_menu
                wait_main_menu(BoundSession(b), min(75, b.remaining()))
                update(state, seStartupAdmission=copy.deepcopy(state['seStartupAdmission']))
                s.save()
            else:
                from .readiness_reads import ReadinessSession
                ReadinessSession(s,min(b.end,time.monotonic()+35)).tool('inspect',{'kind':'state'})
                s.log('owned-game-restart-task-ready', beforeGame=before, afterGame=game,
                      health=accepted['evidence']['healthSamples'][-1])
            return
        b.pause(.5)
