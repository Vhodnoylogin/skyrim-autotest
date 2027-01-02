"""Exercise the shipped CLI on private, synthetic co-saves. No Skyrim installation."""
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError('Run tests with assertions enabled')
exe = Path(sys.argv[1]).resolve(strict=True)
runs = 0


def invoke(*args, reject=None):
    global runs
    proc = subprocess.run([exe, *args], cwd=work, capture_output=True, timeout=15)
    result = json.loads(proc.stdout)
    runs += 1
    assert result['schema'] == 'autotest-cosave/1' and proc.stderr == b''
    assert b'.skse' not in proc.stdout and b'private-data' not in proc.stdout
    assert result['ok'] == (proc.returncode == 0) == (reject is None), result
    if reject:
        assert proc.returncode == 2 and 'file' not in result and 'delta' not in result, result
        assert reject == '*' or result['error'] == reject, result
    return result


def header(count=1):
    return pack('<4sIIII', b'SKSE', 1, 0x02030010, 0x01070680, count)


def plugin(uid, *records):
    body = b''.join(pack('<III', t, v, len(b)) + b for t, v, b in records)
    return pack('<III', uid, len(records), len(body)) + body


def record(t, n, v=1):
    return (t, v, bytes(n))


def total(obj):
    assert obj['fileHeaderBytes'] == 20
    for p in obj['plugins']:
        for key in ('records','payloadBytes','recordHeaderBytes'):
            assert p[key] == sum(g[key] for g in p['groups'])
        assert p['pluginHeaderBytes'] == 12*p['pluginBlocks']
        assert p['totalBytes'] == p['pluginHeaderBytes']+sum(g['totalBytes'] for g in p['groups'])
    assert obj['totalBytes'] == obj['fileBytes'] == 20+sum(p['totalBytes'] for p in obj['plugins'])
    assert obj['fileBytes'] == 20+obj['pluginHeaderBytes']+obj['recordHeaderBytes']+obj['payloadBytes']


with TemporaryDirectory(dir=sys.argv[2], prefix='co-save ') as folder:
    work = Path(folder)
    a, b = work/'первый пример.skse', work/'second.SKSE'
    uid = 0x444C5743
    old = header(3)+plugin(0)+plugin(uid,(2,4,b'private-data'),record(2,3,4),record(2,0,5))+plugin(uid,record(1,2))
    new = header(2)+plugin(0xFFFFFFFF,record(0xFFFFFFFF,1,0xFFFFFFFF))+plugin(uid,record(2,31,4),record(3,0))
    a.write_bytes(old)
    b.write_bytes(new)
    r = invoke('inspect',a)['file']
    total(r)
    assert r['sha256'] == sha256(old).hexdigest() and r['pluginBlocks'] == 3 and r['records'] == 4
    p = r['plugins'][1]
    assert p['serializationIdHex']=='0x444C5743' and p['serializationId']==uid and p['pluginBlocks']==2
    assert [(g['type'],g['version'],g['records'],g['payloadBytes']) for g in p['groups']]==[
        (1,1,1,2),(2,4,2,15),(2,5,1,0)]
    assert invoke('inspect',a)['file'] == r
    d = invoke('compare',a,b)
    assert d['before'] == r
    total(d['after'])
    delta = d['delta']
    assert delta['totalBytes'] == len(new)-len(old) == delta['headerBytes']+delta['payloadBytes']
    assert not delta['sameBytes'] and not delta['sameStructure']
    assert [p['status'] for p in delta['plugins']] == ['removed','shrank','added']
    assert [g['status'] for g in delta['plugins'][1]['groups']] == ['removed','grew','removed','added']
    assert delta['plugins'][1]['groups'][1]['payloadBytes']==16
    assert invoke('compare',b,a)['delta']['totalBytes']==len(old)-len(new)
    assert invoke('compare',b,b)['delta']['sameBytes']
    assert a.read_bytes()==old and b.read_bytes()==new
    b.write_bytes(old.replace(b'private-data',b'data-private'))
    equal = invoke('compare',a,b)['delta']
    assert equal['sameStructure'] and not equal['sameBytes'] and not equal['plugins']
    b.write_bytes(header(0))
    total(invoke('inspect',b)['file'])
    for i in range(len(old)):
        b.write_bytes(old[:i])
        failure = invoke('inspect',b,reject='*')
        assert 0<=failure['offset']<=i
    for data, reason in (
            (b'NOPE'+old[4:], 'badSignature'),
            (b'SKSE'+pack('<I', 2)+old[8:], 'unsupportedFormat'),
            (old+b'\0','trailingBytes'),
            (header(0xFFFFFFFF),'truncatedPluginHeaders'),
            (header()+pack('<III',1,0xFFFFFFFF,0),'invalidRecordCount'),
            (header()+pack('<III',1,1,0xFFFFFFFF),'truncatedPluginData'),
            (header()+pack('<III',1,1,12)+pack('<III',0,0,0xFFFFFFFF),'recordBeyondPlugin'),
            (header()+pack('<III',1,2,24)+pack('<III',0,0,1)+bytes(12),'truncatedRecordHeader'),
            (header()+pack('<III',1,0,1)+b'X','unclaimedPluginData')):
        b.write_bytes(data)
        assert invoke('compare',a,b,reject=reason)['input']=='after'
        assert invoke('compare',b,a,reject=reason)['input']=='before'
    invoke('inspect',work/'example.ess',reject='expectedSkseCopy')
    invoke('inspect',work/'missing.skse',reject='openFailed')
    invoke('compare',a,reject='usage')
    b.write_bytes(header()+plugin(uid,*(record(i,0) for i in range(65536))))
    invoke('inspect',b,reject='tooManyGroups')
    # Next record header crosses the 64 KiB input buffer, then 58 MiB of opaque data.
    large = header()+plugin(uid,record(1,65536-47),record(2,58*1024*1024))
    b.write_bytes(large)
    result = invoke('inspect',b)['file']
    total(result)
    assert result['sha256']==sha256(large).hexdigest() and result['records']==2
    assert sorted(work.iterdir())==sorted([a,b]) and a.read_bytes()==old
print(f'{runs} read-only CLI checks passed')
