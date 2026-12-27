"""A run owns numbered rollback copies only until it has restored every original."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat

from .storage import sha


def _directory(session):
    root = session.dir / 'backups'
    if root.absolute() != root.resolve() or (root.exists() and not root.is_dir()):
        raise RuntimeError('Invalid rollback directory')
    return root


def _identity(info):
    if (not stat.S_ISREG(info.st_mode) or not info.st_ino or info.st_nlink != 1
            or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise RuntimeError('Rollback copy must be a private regular file')
    return [info.st_dev, info.st_ino]


def capture(session, source):
    """Register an exclusive file before streaming data. No target write precedes save()."""
    root = _directory(session)
    root.mkdir(exist_ok=True)
    state = session.state
    if 'pendingBackup' in state or 'backupCleanup' in state:
        raise RuntimeError('A previous rollback operation is unresolved')
    path = root / str(len(state['snapshots']))
    with source.open('rb') as inp, path.open('xb') as out:
        identity = _identity(os.fstat(out.fileno()))
        state['pendingBackup'] = {'backup': str(path), 'backupIdentity': identity}
        session.save()
        before = os.fstat(inp.fileno())
        shutil.copyfileobj(inp, out, 1024 * 1024)
        out.flush()
        os.fsync(out.fileno())
        after = source.stat()
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or out.tell() != before.st_size):
            raise RuntimeError('Original changed while making rollback copy')
    shutil.copystat(source, path)
    return {**state['pendingBackup'], 'sha256': sha(path)}


def _validate(session, removing):
    state = session.state
    root = _directory(session)
    copies = {}
    for i, entry in enumerate([*state['snapshots'], state.get('pendingBackup')]):
        if not entry or (i < len(state['snapshots']) and not entry['exists']):
            continue
        path = root / str(i)
        if Path(entry['backup']) != path:
            raise RuntimeError('Unexpected rollback copy path')
        copies[path] = entry
    found = set(root.iterdir()) if root.exists() else set()
    if found - copies.keys() or (not removing and copies.keys() - found):
        raise RuntimeError('Unexpected or missing rollback files')
    verified = {}
    for path in found:
        entry = copies[path]
        info = path.lstat()
        identity = _identity(info)
        if identity != entry.get('backupIdentity', identity):
            raise RuntimeError('Rollback file identity changed')
        if entry is state.get('pendingBackup'):
            if 'backupIdentity' not in entry:
                raise RuntimeError('Unowned incomplete rollback copy')
        elif sha(path) != entry['sha256']:
            raise RuntimeError('Rollback copy hash mismatch')
        verified[path] = info
    return verified


def _discard(path, info):
    current = path.lstat()
    if (_identity(current) != _identity(info) or current.st_size != info.st_size
            or current.st_mtime_ns != info.st_mtime_ns):
        raise RuntimeError('Rollback copy changed before removal')
    if os.name == 'nt' and not current.st_mode & stat.S_IWRITE:
        path.chmod(stat.S_IWRITE)
    path.unlink()


def finish(session):
    """Checkpoint the end of restoration before discarding the first copy.

    A crash during deletion resumes this step without replaying writes to originals.
    Older sessions lack backupIdentity, but still require the recorded path and SHA.
    """
    state = session.state
    binding = [state['id'], str(session.dir), state['snapshots'], state.get('pendingBackup')]
    signature = hashlib.sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
    record = state.get('backupCleanup')
    if record is None:
        if state.get('restoreErrors'):
            raise RuntimeError('Restoration must complete before rollback disposal')
        record = state['backupCleanup'] = {'phase': 'verified', 'scopeSha256': signature}
        state['restored'] = False
        session.save()
    if (record['scopeSha256'] != signature or record['phase'] not in ('verified', 'removing', 'complete')
            or any(row.get('path') != 'backup-cleanup' for row in state.get('restoreErrors', []))):
        raise RuntimeError('Rollback cleanup checkpoint does not match this run')
    if record['phase'] == 'complete':
        return
    try:
        copies = _validate(session, record['phase'] == 'removing')
        if record['phase'] == 'verified':
            record.update(phase='removing', files=len(copies), bytes=sum(f.st_size for f in copies.values()))
            session.save()
        for path, info in copies.items():
            _discard(path, info)
        root = _directory(session)
        if root.exists():
            root.rmdir()
    except Exception as error:
        state.update(restored=False, restoreErrors=[{'path': 'backup-cleanup', 'error': str(error)}])
        session.save()
        raise
    record['phase'] = 'complete'
    state.update(restored=True, restoreErrors=[])
    session.save()
    session.log('restored', files=len(state['snapshots']), rollbackCopiesRemoved=record['files'])
