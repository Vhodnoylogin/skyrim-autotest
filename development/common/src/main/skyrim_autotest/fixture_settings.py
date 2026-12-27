"""Durable write and rollback evidence for predeclared fixture files."""
import copy
import hashlib
import json
import os
from pathlib import Path
from .config import P
from .storage import sha


def destination(relative):
    target=(P.overwrite/relative).resolve()
    if not target.is_relative_to(P.overwrite.resolve()):raise ValueError('Subject fixture target escapes overwrite')
    for part in (target,*target.parents):
        if part==P.overwrite.parent:break
        if part.exists() and (part.is_symlink() or getattr(part.lstat(),'st_file_attributes',0)&0x400):
            raise ValueError('Subject fixture target contains a link/reparse point')
    return target


def snapshot(b,target):
    path=str(target.resolve()).casefold()
    rows=[row for row in b.s.state['snapshots'] if str(Path(row['path']).resolve()).casefold()==path]
    if len(rows)!=1:raise ValueError('Fixture setting was not durably snapshotted before the run')
    return rows[0]


def bytes_for(b,target):
    row=snapshot(b,target);previous=b.s.state.get('fixtureSettingsWrites',{}).get(str(target))
    expected=previous['sha256'] if previous else row.get('sha256') if row['exists'] else None
    if target.exists():
        if not target.is_file() or target.stat().st_size>4*1024*1024:raise ValueError('Fixture setting file outside bound')
        data=target.read_bytes()
        if hashlib.sha256(data).hexdigest()!=expected:raise ValueError('Fixture setting differs from last verified bytes')
        return data
    if expected is not None:raise ValueError('Fixture setting disappeared')
    return None


def atomic_write(b,target,data,profile=False,program_subject=None,slot_subject=None):
    written_json=None
    if program_subject is not None:
        written_json=json.loads(data)
    b.remaining();temp=target.with_name(target.name+'.autotest-fixture.tmp')
    if not profile:
        if snapshot(b,temp)['exists'] or temp.exists():raise ValueError('Fixture temporary file is not exclusively available')
        bytes_for(b,target)
    target.parent.mkdir(parents=True,exist_ok=True)
    # This exact staging path is covered by the pre-run snapshot.
    # A pre-existing file, even a dangling link, must remain untouched.
    with temp.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp,target)
    if sha(target)!=hashlib.sha256(data).hexdigest():raise ValueError('Fixture setting write verification failed')
    record={'path':str(target),'sha256':sha(target),'bytes':len(data),'profileLocal':profile,
            'writtenSha256':sha(target),'writtenBytesHex':data.hex(),
            'writeOrdinal':len(b.s.state.get('fixtureSettingsWriteHistory',[]))+1}
    if slot_subject is not None:record['slotSubject']=slot_subject
    if program_subject is not None:
        record.update(programSubject=program_subject,writtenSha256=record['sha256'],
                      writtenBytesHex=data.hex(),writtenJson=written_json)
    b.s.state.setdefault('fixtureSettingsWrites',{})[str(target)]=record
    b.s.state.setdefault('fixtureSettingsWriteHistory',[]).append(copy.deepcopy(record))
    b.s.save()
