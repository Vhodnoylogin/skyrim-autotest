"""Concurrent native short-call clients on a private named pipe and an empty test database."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
from secrets import token_hex
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory


def exercise(exe, root):
    def send(request):
        payload = request.encode() if isinstance(request,str) else json.dumps(request).encode()
        result = subprocess.run([exe, 'call', channel], cwd=root, input=payload, capture_output=True, timeout=18)
        assert result.returncode==0, (result.returncode, result.stderr[:120])
        return json.loads(result.stdout)

    @contextmanager
    def broker():
        with subprocess.Popen([exe, 'serve', channel], cwd=root, stdout=subprocess.PIPE) as proc:
            try:
                assert proc.stdout.readline().strip()==b'ready'
                yield
            finally:
                if proc.poll() is None:
                    send('end-test')
                assert proc.wait(5)==0

    channel = 'Queue.Test.'+token_hex(12)
    shared = dict(protocol='launch-queue/1',version='0.8.0')
    spec = dict(target='test-only',requester='Inspection',edition='se',mode='flat',handoff=False)
    tickets = [dict(shared,id=token_hex(16),ownerKey=token_hex(32)) for _ in range(16)]

    def parallel(op, clients, **data):
        with ThreadPoolExecutor(max_workers=8) as workers:
            return list(workers.map(lambda owner:send(dict(owner,op=op,**data)),clients))

    config = {'schema':'launch-targets/2','targets':[
        dict(id='test-only',provider='mo2',resource='fixture',edition='se',manager=str(exe))]}
    (root/'targets.json').write_text(json.dumps(config),encoding='utf8')
    with broker():
        assert send(dict(shared,op='hello',version='0.6.0'))['error']=='versionMismatch'
        responses=parallel('request',tickets,spec=spec)
        assert all(row['ok'] for row in responses)
        order = sorted(tickets, key=lambda owner:next(x['ticket']['sequence'] for x in responses
                                                        if x['ticket']['id']==owner['id']))
        same=parallel('request', [order[0]]*8, spec=spec)
        assert {row['ticket']['sequence'] for row in same}=={1}
        attempts=parallel('acquire',tickets)
        assert sum(row['ok'] for row in attempts)==1
        assert all(row.get('error')=='earlierTicket' for row in attempts if not row['ok'])
        public=send(dict(shared,op='list'))
        assert len(public['tickets'])==len(tickets) and public['tickets'][0]['state']=='acquired'
        assert all(ticket['ownerKey'] not in json.dumps(public) for ticket in tickets)
        denied=send(dict(order[0],op='release',restored=True,ownerKey=order[1]['ownerKey']))
        assert denied.get('error')=='ticketUnavailable'
        assert send(dict(order[0],op='cancel'))['error']=='cannotCancel'
        assert all(row['ticket']['state']=='closed' for row in parallel('cancel',order[2:]))
        assert send(dict(order[0],op='heartbeat'))['ok']
        # End the test broker in the middle of a reservation. Never kill a process.
    with broker():
        assert send(dict(order[0],op='status'))['ticket']['state']=='recovery'
        assert send(dict(order[1],op='acquire'))['error']=='earlierTicket'
        assert send(dict(order[0],op='release',restored=True))['error']=='notReturnable'
        assert send(dict(order[0],op='recover',restored=True))['error']=='bridgeFinishRequired'
        assert send(dict(order[0],op='abandon'))['ticket']['outcome']=='unused'
        assert send(dict(order[1],op='acquire'))['ticket']['state']=='acquired'
        assert send(dict(order[1],op='release',restored=True))['error']=='bridgeFinishRequired'
        assert send(dict(order[1],op='abandon'))['ticket']['outcome']=='unused'
        assert send(dict(shared,op='list'))['tickets']==[]
        history=send(dict(shared,op='history',before=0,source='events'))
        assert len(history['rows'])==35, len(history['rows'])
        assert all(ticket['ownerKey'] not in json.dumps(history) for ticket in tickets)
    db=root/'fixture.sqlite3'
    raw=db.read_bytes()
    assert all(x['ownerKey'].encode() not in raw for x in tickets)
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as check:
        assert check.execute('select count(*) from tickets where state="closed"').fetchone()==(16,)
    check.close()
    print('16 clients, one grant, 8 idempotent retries, 14 cancellations, broker recovery and FIFO pass')


if __name__=='__main__':
    binary=Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(dir=Path(sys.argv[2]).resolve(strict=True),prefix='queue-process-') as directory:
        exercise(binary,Path(directory))
