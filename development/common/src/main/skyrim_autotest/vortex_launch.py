"""Coordinate a disposable Vortex profile with the Vortex extension."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from . import __version__, process_exit, vortex_scenario, native, queue_client, transport, vortex_inspect
from .connection import _documents
from .api_contract import require_devbench_release


def publish(path, data):
    temp = path.with_suffix('.tmp')
    with temp.open('x', encoding='utf8') as stream:
        json.dump(data, stream)
    temp.rename(path)


def wait_json(path, deadline):
    while time.monotonic() < deadline:
        if path.with_name(path.name+".ready").is_file():
            return json.loads(path.read_bytes())
        time.sleep(.15)
    raise TimeoutError(path.name)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def confirm_profile(snapshot, edition, game, profile):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', profile):
        raise ValueError('Invalid profile ID')
    name = 'Skyrim VR' if edition == 'vr' else 'Skyrim Special Edition'
    plugins = Path(os.environ['LOCALAPPDATA']) / name / 'plugins.txt'
    checked = vortex_inspect.verify(snapshot, game, edition, profile, plugins)
    documents = _documents() / 'My Games' / name
    ini = documents / ('SkyrimVR.ini' if edition == 'vr' else 'Skyrim.ini')
    paths = re.findall(r'(?im)^[ \t]*slocalsavepath[ \t]*=[ \t]*(.*)$', ini.read_text('utf-8-sig'))
    if [p.strip().replace(chr(92), '/') for p in paths] != ['Saves/'+profile+'/']:
        raise ValueError('Profile save isolation not confirmed')
    saves = documents / 'Saves' / profile
    if saves.resolve()!=saves or (saves.exists() and any(saves.iterdir())):
        raise ValueError('Use a fresh save directory')
    if not any(row['rel'].replace(chr(92),'/').lower()=='skse/plugins/devbench.dll'
               for row in snapshot['files']):
        raise ValueError('DevBench must be deployed')
    loader = game / ('sksevr_loader.exe' if edition=='vr' else 'skse64_loader.exe')
    if loader.resolve(strict=True)!=loader:
        raise ValueError('Unexpected loader')
    return dict(checked, ini=digest(ini), plugins=digest(plugins), loader=digest(loader))


def check_order(mods, expected):
    # The runtime separates full plugins and light plugins. Compare order
    # within each real index space and require every explicit file once.
    positions={name:i for i,name in enumerate(expected)}
    found=[]
    for group, count in [('plugins','count'),('lightPlugins','lightCount')]:
        entries=mods[group]
        if len(entries)!=mods[count]:
            raise ValueError('Partial DevBench plugin inventory')
        names=[entry['name'].casefold() for entry in entries]
        active=[name for name in names if name in positions]
        if any(positions[b]<=positions[a] for a,b in zip(active,active[1:])):
            raise ValueError('Runtime plugin order differs from Vortex')
        found.extend(active)
    if sorted(found)!=sorted(expected):
        raise ValueError('Missing or duplicated runtime plugin')


def observe(folder, game, edition, port, nonce, expected, steps=None):
    deadline=time.monotonic()+180
    spawned=wait_json(folder/'spawned.json',deadline)
    if spawned['nonce']!=nonce or type(spawned['pid']) is not int or spawned['pid']<=0:
        raise ValueError('Missing Vortex loader identity')
    exe=game/('SkyrimVR.exe' if edition=='vr' else 'SkyrimSE.exe')
    while time.monotonic()<deadline:
        found=[p for p in native.processes() if p['name'].lower()==exe.name.lower()]
        if found:
            if len(found)!=1 or found[0]['parent']!=spawned['pid']:
                raise ValueError('Not the Vortex loader child')
            ident=native.identity(found[0]['pid'])
            if not ident or Path(ident['path'])!=exe:
                raise ValueError('Wrong game image')
            break
        time.sleep(.2)
    else:
        raise TimeoutError('Game did not start')
    while native.alive(ident) and time.monotonic()<deadline:
        try:
            health=transport.request(port,'api/health',timeout=2)
        except OSError:
            time.sleep(.4)
            continue
        if health.get('pid')!=ident['pid']:
            raise ValueError('Foreign DevBench endpoint')
        try:
            state=transport.request(port,'api/tool/inspect',{'kind':'state'})
            version=require_devbench_release(state,pid=ident['pid'],port=port,edition=edition)
            if not native.alive(ident) or transport.request(port,'api/health',timeout=2).get('pid')!=ident['pid']:
                raise ValueError('DevBench changed during verification')
            mods=transport.request(port,'api/tool/inspect',{'kind':'mods'})
        except transport.HTTPResponseError as error:
            if error.status!=504 or 'queued task abandoned before entry' not in error.body:
                raise
            # HTTP can be listening before SKSE services the main thread.
            # Recheck process and endpoint on the next bounded iteration.
            time.sleep(.4)
            continue
        if not native.alive(ident):
            raise ValueError('Game exited during verification')
        check_order(mods,expected)
        publish(folder/'ready.json',dict(process=ident,version=version,port=port,mods=mods))
        if steps:
            def tool(route,**params):
                if (not native.alive(ident) or transport.request(port,'api/health',timeout=2).get('pid')!=ident['pid']
                        or not native.alive(ident)):
                    raise RuntimeError('Game identity changed before '+route)
                return transport.request(port,'api/tool/'+route,params)
            with process_exit.capture(ident) as handle:
                if handle.snapshot()['status']!='running':
                    raise RuntimeError('Could not retain game identity')
                report=vortex_scenario.execute(steps,tool)
                publish(folder/'scenario-result.json',report)
                tool('console',action='exec',command='qqq')
                limit=time.monotonic()+60
                while True:
                    status=handle.snapshot()
                    if status['status']!='running':
                        break
                    if time.monotonic()>=limit:
                        raise TimeoutError('Game exit unconfirmed')
                    time.sleep(.5)
                publish(folder/'exit.json',status)
                if status['status']!='exited' or status['exitCode']!=0:
                    raise RuntimeError('Clean game exit not confirmed')
                return report['passed']
        print('DevBench ready. Exit through the game menu when finished.',flush=True)
        while native.alive(ident):
            time.sleep(1)
        return
    raise TimeoutError('DevBench unavailable')


def run(args):
    steps=vortex_scenario.read(args.scenario) if getattr(args,'scenario',None) else None
    folder=args.session.resolve()
    game=args.game.resolve(strict=True)
    edition=args.edition
    initial=json.loads(args.inventory.read_bytes())
    before=confirm_profile(initial,edition,game,args.profile)
    folder.mkdir()
    deadline=time.monotonic()+600
    publish(folder/'request.json',dict(game=initial['game'],instance=initial['instance'],
            profile=args.profile,root=str(game),expires=int(time.time()*1000)+600000))
    print('In Vortex choose Launch Skyrim Autotest and select',folder,flush=True)
    message=wait_json(folder/'deployment.json',time.monotonic()+300)
    if message['snapshot']!=initial:
        raise ValueError('Re-export changed deployment')
    item=queue_client.detect()
    api=queue_client.bind(item) if item else None
    acquired=False
    issued=False
    if api:
        token=uuid.uuid4().hex
        publish(folder/'private-ticket.json',dict(token=token))
        def call(action,**kwargs):
            return api.short_call(api.DEFAULT_DB,action,token=token,**kwargs)
        call('request',edition=edition,requester='Skyrim Autotest Vortex',build=__version__)
    try:
        if api:
            while time.monotonic()<deadline-65:
                row=call('status')
                if row['status']=='ready':
                    acquired=call('acquire').get('canLaunch') is True
                    if acquired:
                        break
                elif row['status']!='queued':
                    raise RuntimeError('Unexpected queue status')
                time.sleep(1)
            if not acquired:
                raise TimeoutError('Launch Queue busy')
        if any(p['name'].lower() in {'skyrimse.exe','skyrimvr.exe','modorganizer.exe',
               'skse64_loader.exe','sksevr_loader.exe'} for p in native.processes()):
            raise RuntimeError('Another session is active')
        if before!=confirm_profile(initial,edition,game,args.profile):
            raise ValueError('Profile changed')
        publish(folder/'grant.json',dict(nonce=message['nonce'],expires=int(time.time()*1000)+60000))
        issued=True
        passed=observe(folder,game,edition,args.port or (8921 if edition=='vr' else 8920),message['nonce'],before['explicitPlugins'],steps)
        if before!=confirm_profile(initial,edition,game,args.profile):
            raise ValueError('Inspect changed profile before releasing the ticket')
        issued=False
    finally:
        if api and not acquired:
            call('cancel')
        elif api and not issued:
            if call('release',restored=True)['status']!='closed':
                raise RuntimeError('Release pending. Check private-ticket.json')
        elif api:
            print('Manual recovery required. Keep private-ticket.json.',flush=True)
    publish(folder/'finished.json',dict(verified=True,scenarioPassed=passed))
    if passed is False:
        raise ValueError('Scenario assertion failed')


def main(argv):
    parser=argparse.ArgumentParser(prog='skyrim-autotest vortex-launch')
    parser.add_argument('inventory',type=Path)
    parser.add_argument('--game',type=Path,required=True)
    parser.add_argument('--session',type=Path,required=True)
    parser.add_argument('--profile',required=True)
    parser.add_argument('--edition',choices=('se','vr'),required=True)
    parser.add_argument('--port',type=int)
    parser.add_argument('--scenario',type=Path,help='Disposable QASmoke inspect plan with automatic exit')
    run(parser.parse_args(argv))
    return 0
