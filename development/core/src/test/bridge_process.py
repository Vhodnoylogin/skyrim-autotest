"""Developer-only integration test. Uses the Bridge repository's private HTTP host.

No deployed program, ticket, account, profile, game or shared endpoint is used.
Test-only messages may only reach randomly named pipes on this Windows account.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from secrets import token_hex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlencode


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def wait(fn, seconds=10):
    until = monotonic()+seconds
    while monotonic()<until:
        value = fn()
        if value:
            return value
        sleep(.05)
    raise TimeoutError('Fixture observation did not converge')


def invoke(cmd, value, folder, *, starting=False):
    body = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False).encode()
    result = subprocess.run(cmd, input=body, capture_output=True, cwd=folder, timeout=16)
    if starting and result.returncode and b'brokerUnavailable:2' in result.stderr:
        return None
    if result.returncode:
        raise RuntimeError(f'Private client failed {result.returncode} {result.stderr[:200]}')
    return json.loads(result.stdout)


@contextmanager
def isolated(root, binary):
    endpoint = 'Queue.Test.' + token_hex(8)
    os.environ.update(AUTOTEST_TEST_QUEUE=endpoint, AUTOTEST_TEST_BROKER=str(binary),
                      AUTOTEST_TEST_GAME='Game.Test.' + token_hex(8))
    with subprocess.Popen([binary, 'serve', endpoint], cwd=root, stdout=subprocess.PIPE) as proc:
        try:
            assert proc.stdout.readline().strip()==b'ready'
            yield lambda request: invoke([binary, 'call', endpoint], request, root)
        finally:
            if proc.poll() is None:
                invoke([binary, 'call', endpoint], 'end-test', root)
            assert proc.wait(5)==0


def exercise(options, runtime, root):
    edition='se' if runtime=='se' else 'vr'
    from compare_control import running, contents, body, SOURCE
    from compare_saves import prepare, provider, owned, pair, attempt, query, handoff

    identities = []
    totals = dict(edition=edition, runtime=runtime, launches=0, lostResponses=0, checkpoints=0, script=0, agent=0)
    observer = 'observer-' + token_hex(16)
    tool = root/'bridge-probe.exe'
    broker = root/'fixture_broker.exe'
    manager = root/'environment_server.exe'
    targets = dict(schema='launch-targets/2', targets=[dict(
        id='test-only',provider='mo2',resource='fixture',edition=edition,manager=str(manager))])
    (root/'targets.json').write_text(json.dumps(targets), encoding='utf8')
    with isolated(root, broker) as call:
        owner = dict(protocol='launch-queue/1', version='0.8.0', id=token_hex(16), ownerKey=token_hex(32))
        following = dict(owner, id=token_hex(16), ownerKey=token_hex(32))

        def queue(op, refusal=None, *, who=owner, **payload):
            value = call(dict(who, op=op, **payload))
            if refusal:
                assert value.get('error')==refusal and not value['ok'], value
            else:
                assert value['ok'], value
            return value.get('ticket')

        spec = dict(requester='Private acceptance', target='test-only', edition=edition, access='background' if edition=='se' else 'interactive',
                    mode='flat' if edition=='se' else runtime.removeprefix('vr-'), handoff=True)
        assert queue('request',spec=spec)['state']=='ready'
        assert queue('acquire')['state']=='acquired'
        assert queue('request',who=following,spec=spec)['state']=='queued'
        with running(manager,edition,observer=observer,probe_loader=True,
                     channel=os.environ['AUTOTEST_TEST_QUEUE']) as (api,port,full,first,profiles):
            assert first['capabilities']['queueAdmission']=='bridge-admission/1'
            grant=dict(pid=first['mo2Pid'],creationTimeText=first['mo2CreationTimeText'],
                       instanceId=first['instanceId'],serverBootId=first['serverBootId'],operationId=token_hex(16))
            delegated=queue('delegate',delegation=grant)['admission']
            assert delegated['phase']=='delegated' and delegated['resourceId'] is None
            if runtime=='vr-virtual':
                data = options.stock_openvr.read_bytes()
                assert sha256(data).hexdigest()=='d079238dae5a1cbfbcba014b644ad550a5c8c088007097a463a94b6ad6f7e184'
                # The host checks only the file. No SteamVR or VR driver starts.
                (profiles.parent/'game/openvr_api.dll').write_bytes(data)
            image = profiles.parent/'game/bridge-probe.exe'
            assert image.is_file() and digest(image)==digest(tool)
            before = contents(profiles)
            base = dict(expectedServerBootId=first['serverBootId'],expectedInstance=first['instanceId'])
            operations = set()

            def post(route, payload):
                # The model remembers its operation id before issuing the request.
                op = payload['operationId']
                assert op not in operations and op!=grant['operationId']
                operations.add(op)
                conn = HTTPConnection('127.0.0.1', port, timeout=5)
                try:
                    conn.request('POST', '/'+route, json.dumps(payload).encode(),
                                 headers={'X-Token':full, 'Content-Type':'application/json'})
                finally:
                    conn.close()
                def lookup():
                    request=HTTPConnection('127.0.0.1',port,timeout=4)
                    try:
                        args=urlencode(dict(base,route='/'+route,operationId=op))
                        request.request('GET','/operations?'+args,headers={'X-Token':full})
                        reply=request.getresponse()
                        raw=reply.read()
                        if reply.status==404:
                            return None
                        assert reply.status==200, reply.status
                        card=json.loads(raw)
                        return card if card['terminal'] else None
                    finally:
                        request.close()
                card=wait(lookup)
                assert card['state']=='succeeded' and card['result']['applied'], card.get('state')
                totals['lostResponses']+=1
                return card

            provider(profiles)
            request = prepare(first,runtime)
            name, lease = request['testProfile'],request['leaseId']
            run = name.removeprefix('Autotest-')
            order = api('environment?'+urlencode(dict(base,sourceProfile=SOURCE)))
            request.update(orderSha256=order['sourceOrder']['orderSha256'], originalSaves=True,protectConfigs=True)
            request['queue']=dict(id=owner['id'],operationId=grant['operationId'])
            row=post('environment/prepare', request)['result']
            assert row['ready'] and row['evidence']['vfsReady'] and row['evidence']['profileReady']
            status=queue('status')
            assert status['state']=='acquired'
            receipt=status['admission']
            assert receipt['phase']=='ready' and receipt['leaseId']==lease and receipt['profile']==name
            assert len(receipt['resourceId'])==64
            queue('release','bridgeFinishRequired',restored=True)
            queue('acquire','earlierTicket',who=following)
            saves = profiles/name/'saves'
            pairs = []

            def game(value, starting=False):
                return invoke([tool,'--call',image],value,root,starting=starting)

            for iteration in range(2):
                launch=dict(body(first,name,lease),callerRunId=run,binary='SKSE',wait=False)
                op=launch['operationId']
                card=post('run',launch)
                assert card['result']['started']
                alive=True
                try:
                    catalog=wait(lambda:game(dict(protocol='autotest-actions/1',operation='catalog'),True))
                    assert catalog['ok'] and catalog['game']['game']=='Paper garden'
                    args=dict(base,route='/run',operationId=op)
                    def child():
                        observed=api('operations?'+urlencode(args))['launch']
                        return observed if observed.get('gameAlive') and not observed['process']['alive'] else None
                    launchData=wait(child)
                    bound=dict(instanceId=first['instanceId'],serverBootId=first['serverBootId'],
                               profile=name,leaseId=lease,run=run,operationId=op)
                    def proof():
                        current=api('environment')
                        assert current['leaseId']==lease
                        evidence=current['admission']
                        return evidence if evidence['phase']=='running' and evidence['launchKey']==launchData['key'] else None
                    wait(proof)
                    queue('bind','bindingMismatch',binding=dict(bound,operationId=token_hex(16)))
                    ticket=queue('bind',binding=bound)
                    witness=ticket['bound']['game']
                    observed,=launchData['gameChildren']
                    assert witness['pid']==observed['pid'] and witness['creationTimeText']==observed['creationTimeText']
                    assert witness not in identities
                    identities.append(witness)
                    totals['launches']+=1
                    seed=dict(protocol='autotest-actions/1',session=catalog['session'],run=run,
                              generation=catalog['generation'],timeoutMs=9000)
                    read=dict(action='inspect.scene',args={},expect=dict(ready=True))
                    add=dict(action='inventory.add',args=dict(item='apple',quantity=2),expect=dict(count=2))
                    count=dict(action='inventory.count',args=dict(item='apple'),expect=dict(count=2))
                    script=dict(seed,operation='script',id='line1',steps=[read,add,count])
                    queue('permit',command=script)
                    tampered=dict(seed,operation='agent',id='other',steps=[add])
                    assert game(tampered)['error']=='writeNotPermitted'
                    result=game(script)
                    assert result['ok'] and len(result['results'])==3, result
                    assert game(script)==result
                    totals['script']+=1
                    agent=game(dict(seed,operation='agent',id='line2',steps=[count]))
                    assert agent['ok'] and agent['results'][0]['value']==result['results'][2]['value']
                    totals['agent']+=1
                    receipt=game(dict(protocol=seed['protocol'],session=seed['session'],run=run,
                                      operation='receipt',detail='raw',id='line1'))
                    assert receipt['results'][2]['raw']['unit']=='apple'
                    if not iteration:
                        pairs.append(pair(saves,attempt(run)))
                    queue('heartbeat')
                    game('end-test')
                    alive=False
                finally:
                    if alive:
                        try:
                            game('end-test')
                        except Exception:
                            pass
                wait(lambda:api('environment')['state']=='awaitingCheckpoint')
                assert api('operations?'+urlencode(args))['launch']['gameExit']==28
                returned=queue('status')
                assert 'bound' not in returned and returned['admission']['phase']=='ready'
                assert returned['admission']['lastExitedLaunchKey']==launchData['key']
                queue('acquire','earlierTicket',who=following)
                snapshot=owned(api(query(lease,op)))
                assert snapshot['complete'] and snapshot['candidates']==pairs
                post('environment/checkpoint',dict(body(first,name,lease),launchOperationId=op,pairs=pairs))
                totals['checkpoints']+=1
                check=api('environment')
                assert check['state']=='prepared' and owned(check)['checkpointLaunchOperationId']==op
            ack=handoff(profiles.parent.parent/'client'/run/'saves',saves,op,pairs)
            post('environment/restore',dict(body(first,name,lease),**ack))
            assert owned(api('environment'))['clientReceiptAccepted']
            assert contents(profiles)==before and not (profiles/name).exists()
            assert queue('status')['admission']['phase']=='restored'
            queue('acquire','earlierTicket',who=following)
        assert queue('release',restored=True)['state']=='closed'
        assert queue('acquire',who=following)['state']=='acquired'
        assert queue('abandon',who=following)['outcome']=='unused'
        assert len(operations)==6 and len(identities)==2
        totals.update(restored=True, released=True, savePairs=len(pairs), admission=True)
    return totals


def main():
    parser=argparse.ArgumentParser()
    for name in ['bridge-tests','fixture','probe','broker','qt','scratch']:
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--stock-openvr', type=Path,
                        help='Also exercise virtual VR with a byte-verified stock OpenVR fixture')
    opts=parser.parse_args()
    for name,value in vars(opts).items():
        if value is not None:
            setattr(opts,name,value.resolve(strict=True))
    sys.path.insert(0,str(opts.bridge_tests))
    os.environ['PATH']=os.pathsep.join((str(opts.qt),str(opts.qt/'dlls'),os.environ['PATH']))
    for runtime in ['se','vr-hardware']+(['vr-virtual'] if opts.stock_openvr else []):
        with TemporaryDirectory(prefix='isolated-'+runtime+'-',dir=opts.scratch) as directory:
            root=Path(directory)
            for name in ('environment_server.exe','process_probe.exe'):
                shutil.copyfile(opts.fixture/name,root/name)
            shutil.copytree(opts.fixture/'locale',root/'locale')
            shutil.copyfile(opts.broker,root/'fixture_broker.exe')
            shutil.copyfile(opts.probe,root/'bridge-probe.exe')
            print(json.dumps(exercise(opts,runtime,root)))


if __name__=='__main__':
    main()
