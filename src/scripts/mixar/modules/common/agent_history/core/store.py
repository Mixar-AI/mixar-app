# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Durable session JSONL + content-addressed blobs, with a rebuildable manifest.

One OS lock serializes writers across processes. Blobs are fsynced before the
journal; the manifest/cursor is fsynced last. No acknowledgement on write failure.
All public IDs are validated; user filesystem paths never appear in responses.
"""
from __future__ import annotations
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from ..constants import (MAX_BLOB_BYTES, MAX_QUERY_READ_CHARS, MAX_READ_CHARS, MAX_READ_RECORDS,
                         MAX_RECORD_BYTES, SEGMENT_BYTES)
from . import idle_cache

_LOCK = threading.RLock()
_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_HASH = re.compile(r'^[a-f0-9]{64}$')
# operation_history's fallback when a scene cannot hold an id; never a binding.
NO_SCENE = '_nosession'
MAX_SCENE_ALIASES = 16


def valid_id(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError('invalid_archive_id')
    return value


def root():
    override = os.environ.get('MIXAR_AGENT_HISTORY_DIR')
    if override:
        return Path(override).expanduser()
    return Path.home() / '.mixar' / 'agent_history'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def _fsync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    # A blob name is already a 64-character digest. Appending a UUID can
    # take a valid Windows destination past MAX_PATH during staging.
    temporary = path.with_name(uuid.uuid4().hex + '.tmp')
    try:
        with open(temporary, 'xb') as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        _fsync_dir(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


@contextlib.contextmanager
def _locked(session):
    directory = root() / valid_id(session)
    with _LOCK:
        directory.mkdir(parents=True, exist_ok=True)
        with open(directory / '.lock', 'a+b') as handle:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                if not handle.read(1):
                    handle.write(b'0'); handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield directory
            finally:
                if os.name == 'nt':
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _manifest(directory, owner):
    path = directory / 'manifest.json'
    if path.exists():
        value = json.loads(path.read_bytes())
        if not isinstance(value, dict) or value.get('owner_id') != owner or value.get('version') != 1:
            raise ValueError('archive_owner_or_version_mismatch')
        return value
    if any((directory / 'events').glob('*.jsonl')):
        raise ValueError('archive_manifest_missing')
    return {'version': 1, 'session_id': directory.name, 'owner_id': owner,
            'scene_history_id': None, 'cursors': {}, 'gaps': [], 'segment': 1}


def _tail(directory, manifest):
    """Repair only an incomplete final line. Complete corrupt records fail closed."""
    folder = directory / 'events'
    folder.mkdir(exist_ok=True)
    segments = sorted(folder.glob('*.jsonl'))
    path = segments[-1] if segments else folder / '000001.jsonl'
    if path.exists():
        with open(path, 'r+b') as handle:
            raw = handle.read()
            end = raw.rfind(b'\n') + 1
            if end < len(raw):
                handle.truncate(end); handle.flush(); os.fsync(handle.fileno())
            for line in raw[:end].splitlines():
                event = json.loads(line)
                epoch = event['epoch']
                manifest['cursors'][epoch] = max(manifest['cursors'].get(epoch, 0), event['seq'])
    manifest['segment'] = int(path.stem)
    return path


def _blob(directory, raw):
    if len(raw) > MAX_RECORD_BYTES:
        raise ValueError('archive_blob_too_large')
    digest = hashlib.sha256(raw).hexdigest()
    path = directory / 'blobs' / digest
    if not path.exists():
        _atomic(path, raw)
    elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError('archive_blob_corrupt')
    return digest


def _replay_ids(directory, epoch, cursor, records):
    """Read each segment at most once for a replay. Retain only requested IDs."""
    wanted = {item['seq'] for item in records if isinstance(item, dict)
              and type(item.get('seq')) is int and 0 < item['seq'] <= cursor}
    found = {}
    for segment in sorted((directory / 'events').glob('*.jsonl'), reverse=True):
        for line in reversed(segment.read_bytes().splitlines()):
            row = json.loads(line)
            if row['epoch'] == epoch and row['seq'] in wanted:
                seq = row['seq']
                found[seq] = row['event_id']
                wanted.remove(seq)
                if not wanted:
                    return found
    return found


def _bind_scene(manifest, scene_id):
    """Record which scene holds this conversation. Metadata only, never a gate.

    A scene's operation-history id is not stable for a session: restoring a past
    chat into another scene, undo/revert past its lazy assignment, a checkpoint
    or a file copy opened elsewhere all pair the session with a new id. Refusing
    the batch then failed every later sync of the session for good. The first
    binding stays; later ones are kept, bounded, most recent last.
    """
    if manifest.get('scene_history_id') is None:
        manifest['scene_history_id'] = scene_id
        return
    if manifest['scene_history_id'] == scene_id:
        return
    aliases = [a for a in manifest.get('scene_history_aliases') or [] if a != scene_id]
    manifest['scene_history_aliases'] = (aliases + [scene_id])[-MAX_SCENE_ALIASES:]


def write_batch(owner, packet, scene_history_id=None):
    session = valid_id(packet['session_id'])
    epoch = packet.get('epoch')
    if epoch and (not isinstance(epoch, str) or not re.fullmatch(r'[a-f0-9]{32}', epoch)):
        raise ValueError('invalid_archive_epoch')
    if packet.get('records') and not epoch:
        raise ValueError('missing_archive_epoch')
    with _locked(session) as directory:
        valid_id(owner)
        hit, ack = idle_cache.lookup(directory, owner, packet, scene_history_id)
        if hit:
            return ack
        # Never retain a verified cursor across an attempted write or repair.
        idle_cache.discard(directory)
        manifest = _manifest(directory, owner)
        if isinstance(scene_history_id, str) and scene_history_id != NO_SCENE and _ID.fullmatch(scene_history_id):
            _bind_scene(manifest, scene_history_id)
        # Persist ownership before the first journal write, including crashes.
        if not (directory / 'manifest.json').exists():
            _atomic(directory / 'manifest.json', canonical(manifest))
            _fsync_dir(directory.parent)
        path = _tail(directory, manifest)
        durable_gap_count = len(manifest['gaps'])
        if packet.get('status') in ('gap', 'unavailable'):
            gap = {'epoch': epoch, 'reason': str(packet.get('reason') or 'unavailable')[:80]}
            if gap not in manifest['gaps']:
                manifest['gaps'].append(gap)
        if epoch and manifest['cursors'] and epoch not in manifest['cursors']:
            gap = {'epoch': epoch, 'reason': 'delivery_epoch_changed'}
            if gap not in manifest['gaps']:
                manifest['gaps'].append(gap)
        records = packet.get('records', [])
        replay = None
        for event in records:
            seq = event['seq']
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                raise ValueError('invalid_archive_sequence')
            cursor = manifest['cursors'].get(epoch, 0)
            raw = canonical(event['record'])
            if len(raw) > MAX_RECORD_BYTES or hashlib.sha256(raw).hexdigest() != event['event_id']:
                raise ValueError('archive_record_hash_mismatch')
            if seq <= cursor:
                if replay is None:
                    replay = _replay_ids(directory, epoch, cursor, records)
                if seq not in replay:
                    raise ValueError('archive_cursor_without_record')
                if replay[seq] != event['event_id']:
                    raise ValueError('archive_replay_conflict')
                continue  # replay after durable write, before acknowledgement
            if seq != cursor + 1:
                # The server delivers the lowest row it still holds, so the
                # missing range is gone for good (acknowledged by another copy
                # of this archive, or expired). Refusing it re-delivered the
                # same batch on every poll and wedged the session: nothing was
                # acknowledged again and the server buffer filled up behind it.
                gap = {'epoch': epoch, 'reason': 'archive_sequence_gap', 'expected': cursor + 1, 'received': seq}
                if gap not in manifest['gaps']:
                    manifest['gaps'].append(gap)
            record = event['record']
            if record.get('version') != 1:
                raise ValueError('unsupported_archive_version')
            # Run/task IDs are metadata, never path components.
            if any(not isinstance(record.get(k), str) or len(record[k]) > 256 for k in ('run_id', 'task_id')):
                raise ValueError('invalid_archive_identity')
            payload = record.get('payload', {})
            if record['kind'] == 'image':
                image = base64.b64decode(payload['base64'], validate=True)
                if len(image) > MAX_BLOB_BYTES or hashlib.sha256(image).hexdigest()[:16] != payload['id']:
                    raise ValueError('archive_image_hash_mismatch')
                image_blob = _blob(directory, image)
                # Keep only a descriptor in the record blob; bytes are separate.
                record = {**record, 'payload': {k: v for k, v in payload.items() if k != 'base64'}}
                record['payload']['blob'] = image_blob
                raw = canonical(record)
            body = _blob(directory, raw)
            if len(manifest['gaps']) != durable_gap_count:
                # Write gap metadata before its journal row. A crash after the
                # row is fsynced makes _tail advance the cursor on retry, so the
                # replay path cannot rediscover the missing range. Keep the old
                # cursor here: only the final manifest acknowledges this row.
                _atomic(directory / 'manifest.json', canonical(manifest))
                durable_gap_count = len(manifest['gaps'])
            row = {'epoch': epoch, 'seq': seq, 'event_id': event['event_id'],
                   'run_id': record['run_id'], 'task_id': record['task_id'],
                   'kind': record['kind'], 'message_id': payload.get('id'), 'body': body,
                   'received_at': time.time()}
            if path.exists() and path.stat().st_size >= SEGMENT_BYTES:
                manifest['segment'] += 1
                path = directory / 'events' / ('%06d.jsonl' % manifest['segment'])
            with open(path, 'ab') as handle:
                handle.write(canonical(row) + b'\n'); handle.flush(); os.fsync(handle.fileno())
            _fsync_dir(path.parent)
            manifest['cursors'][epoch] = seq
            if replay is not None:
                replay[seq] = event['event_id']
        _atomic(directory / 'manifest.json', canonical(manifest))
        ack = {'session_id': session, 'epoch': epoch,
               'seq': manifest['cursors'].get(epoch, 0)} if epoch else None
        idle_cache.remember(directory, owner, packet, scene_history_id, path, ack)
        return ack


def _wanted(record, roles, tools):
    """``roles`` / ``tools`` select message records: a payload role in
    ``roles`` OR a tool result from a tool in ``tools``."""
    if not (roles or tools):
        return True
    if record.get('kind') != 'message':
        return False
    payload = record.get('payload') or {}
    return payload.get('role') in (roles or ()) or (
        payload.get('role') == 'tool' and payload.get('tool') in (tools or ()))


def read(owner, session, message_id=None, task_id=None, image_id=None, limit=10,
         roles=None, tools=None, oldest_first=False, offset=0, max_chars=None):
    """Bounded read-only retrieval. No supplied paths and no script execution.

    ``task_id`` may be a list. Newest first unless ``oldest_first``; ``offset``
    skips that many matching records; ``max_chars`` (capped) raises the text
    budget of a filtered read."""
    directory = root() / valid_id(session)
    if not directory.is_dir():
        return {'status': 'unavailable'}
    limit = max(1, min(int(limit), MAX_READ_RECORDS))
    budget = MAX_READ_CHARS
    if max_chars and (roles or tools):
        budget = max(1, min(int(max_chars), MAX_QUERY_READ_CHARS))
    skip = max(0, int(offset or 0))
    tasks = set(task_id) if isinstance(task_id, (list, tuple)) else {task_id}
    with _locked(session):
        manifest = _manifest(directory, valid_id(owner))
        rows, used = [], 0
        segments = sorted((directory / 'events').glob('*.jsonl'), reverse=not oldest_first)
        for segment in segments:
            lines = segment.read_bytes().splitlines()
            for line in (lines if oldest_first else reversed(lines)):
                event = json.loads(line)
                if task_id and event['task_id'] not in tasks:
                    continue
                if (roles or tools) and event['kind'] != 'message':
                    continue
                if message_id and event.get('message_id') != message_id:
                    continue
                if image_id and (event['kind'] != 'image' or event.get('message_id') != image_id):
                    continue
                digest = event['body']
                if not _HASH.fullmatch(digest):
                    raise ValueError('archive_blob_id_invalid')
                raw = (directory / 'blobs' / digest).read_bytes()
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError('archive_blob_corrupt')
                record = json.loads(raw)
                if not _wanted(record, roles, tools):
                    continue
                if skip:
                    skip -= 1
                    continue
                if image_id:
                    blob = record['payload']['blob']
                    if not _HASH.fullmatch(blob):
                        raise ValueError('archive_blob_id_invalid')
                    image = (directory / 'blobs' / blob).read_bytes()
                    if hashlib.sha256(image).hexdigest() != blob:
                        raise ValueError('archive_blob_corrupt')
                    return {'status': 'available', 'image': {**record['payload'],
                            'base64': base64.b64encode(image).decode()}}
                text = raw.decode()
                remaining = budget - used
                if remaining <= 0:
                    return {'status': 'available', 'records': rows, 'gaps': manifest['gaps']}
                rows.append({'event_id': event['event_id'], 'text': text[:remaining],
                             'received_at': event.get('received_at'),
                             'truncated': len(text) > remaining})
                used += min(len(text), remaining)
                if len(rows) >= limit or message_id:
                    return {'status': 'available', 'records': rows, 'gaps': manifest['gaps']}
        return {'status': 'available' if rows else 'unavailable', 'records': rows,
                'gaps': manifest['gaps']}


def known_sessions(owner):
    """Local opaque IDs for reconnect discovery; never expose another owner's IDs."""
    result = []
    for path in root().glob('*/manifest.json'):
        try:
            manifest = json.loads(path.read_bytes())
            if isinstance(manifest, dict) and manifest.get('owner_id') == owner:
                result.append(valid_id(path.parent.name))
        except (ValueError, OSError):
            continue
    return result


def reassign_owner(old_owner, new_owner):
    """A claimed guest's chats become the account's: every session archive
    the guest owns is re-filed under ``new_owner`` (manifest only, under the
    session lock, atomically). Without it the account's reads and writes hit
    ``archive_owner_or_version_mismatch`` — the Oct 26 run signed in mid-chat
    and its ``read_agent_history`` answered ``unavailable``. Returns the
    number of sessions moved."""
    old_owner, new_owner = valid_id(old_owner), valid_id(new_owner)
    moved = 0
    for path in root().glob('*/manifest.json'):
        try:
            session = valid_id(path.parent.name)
            with _locked(session):
                manifest = json.loads(path.read_bytes())
                if not isinstance(manifest, dict) or manifest.get('owner_id') != old_owner:
                    continue
                manifest['owner_id'] = new_owner
                _atomic(path, canonical(manifest))
                idle_cache.discard(path.parent)
                moved += 1
        except (ValueError, OSError):
            continue
    return moved
