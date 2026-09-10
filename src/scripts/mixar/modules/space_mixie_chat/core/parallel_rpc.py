# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit parallel bpy RPC. Socket threads only enqueue immutable JSON.

A connection epoch and caller batch key prevent acknowledged-loss replays.
Receipts are retained natively until release, independently of later local jobs.
No legacy script is automatically combined with another request.
"""
import hashlib
import json
import threading
import uuid

from ..constants import (PARALLEL_RPC_CAPABILITY, PARALLEL_RPC_PREFIX,
    PARALLEL_RPC_MAX_KEYS, PARALLEL_RPC_MAX_PENDING, PARALLEL_RPC_MAX_PENDING_BYTES,
    PARALLEL_SOURCE_MAX_INPUT_BYTES, SessionState)
from mixar.modules.common.utils.main_thread_callbacks import submit as post_main


def error(code, message):
    return {'success': False, 'error': {'code': code, 'message': message}}


class ParallelRPC:
    def __init__(self):
        import bpy
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError('Parallel RPC setup requires Main')
        self.client = None
        self.epoch = uuid.uuid4().hex
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._pending = self._bytes = 0
        # Main-only. Includes released tombstones; no eviction can replay work.
        self._batches = {}
        # Reserve cleanup before admitting any work. A full/stopped callback
        # queue cannot strand retained receipts when a socket thread closes.
        bpy.app.timers.register(self._watch_cleanup, first_interval=0.25, persistent=True)

    def queue(self, method, params, request_id):
        if request_id is None:
            return error('request_id_required', 'Parallel operations require a request ID')
        try:
            if type(params) is not dict:
                raise TypeError('Parallel parameters must be an object')
            payload = json.dumps(params, sort_keys=True, allow_nan=False)
            size = len(payload.encode())
            if size > PARALLEL_SOURCE_MAX_INPUT_BYTES:
                raise ValueError('Parallel RPC payload exceeds byte limit')
        except (TypeError, ValueError) as exc:
            return error('invalid_params', str(exc))
        with self._lock:
            if self._closed.is_set():
                return error('connection_closed', 'Parallel connection is closed')
            if self._pending >= PARALLEL_RPC_MAX_PENDING or self._bytes+size > PARALLEL_RPC_MAX_PENDING_BYTES:
                return error('queue_full', 'Parallel control queue is full')
            self._pending += 1
            self._bytes += size

        def apply():
            try:
                value = (error('connection_closed', 'Parallel connection is closed')
                         if self._closed.is_set() else self._handle(method, json.loads(payload)))
            except Exception as exc:
                value = error(type(exc).__name__, str(exc))
            finally:
                with self._lock:
                    self._pending -= 1
                    self._bytes -= size
            self.client.queue_response(request_id, value)
        try:
            post_main(apply)
        except Exception as exc:
            with self._lock:
                self._pending -= 1
                self._bytes -= size
            return error('queue_unavailable', str(exc))
        return None

    def _handle(self, method, params):
        import bpy
        from . import parallel_gui_batch as batch
        from .session import SessionManager
        operation = method.removeprefix(PARALLEL_RPC_PREFIX)
        if operation == 'describe':
            if params:
                raise ValueError('describe takes no parameters')
            return {'success': True, 'capability': PARALLEL_RPC_CAPABILITY,
                    'epoch': self.epoch, 'scene_session_id': SessionManager.get_session_id(bpy.context.scene),
                    'max_retained_batches': 8, 'max_batch_keys': PARALLEL_RPC_MAX_KEYS,
                    'operations': ['submit', 'status', 'cancel', 'release'],
                    'worker_contract': 'parallel_source_policy'}
        if operation not in ('submit', 'status', 'cancel', 'release'):
            raise ValueError('Unknown parallel operation')
        allowed = {'epoch', 'batch_key'} | ({'scripts', 'timeout_seconds', 'scene_session_id'} if operation == 'submit' else set())
        if set(params) - allowed or params.get('epoch') != self.epoch:
            raise ValueError('Invalid parameters or stale parallel connection epoch')
        key = params.get('batch_key')
        if type(key) is not str or not key or len(key.encode()) > 128:
            raise ValueError('batch_key must be a nonempty bounded string')
        row = self._batches.get(key)
        if operation == 'submit':
            digest = hashlib.sha256(json.dumps(params, sort_keys=True, allow_nan=False).encode()).hexdigest()
            if row is not None:
                if row['digest'] != digest:
                    return error('batch_key_conflict', 'Batch key was used with different parameters')
                return row['submitted'] if not row['released'] else error('batch_released', 'Batch was already released')
            if len(self._batches) >= PARALLEL_RPC_MAX_KEYS:
                return error('history_full', 'Parallel connection history is full; establish a new connection epoch')
            scene = bpy.context.scene
            session_id = params.get('scene_session_id')
            if (type(session_id) is not str or not session_id or SessionManager.get_session_id(scene) != session_id or
                SessionManager.get_state(scene) not in (SessionState.BUSY, SessionState.MODIFYING, SessionState.AWAITING_INPUT)):
                return error('scene_session_inactive', 'The foreground scene must match an active agent session')
            # Reserve the dedupe record BEFORE any mutation; failures are not
            # silently retried using the same key.
            row = {'digest': digest, 'handle': None, 'released': False,
                   'submitted': error('submission_failed', 'Parallel submission did not complete')}
            self._batches[key] = row
            try:
                handle = batch.submit(params.get('scripts'), timeout_seconds=params.get('timeout_seconds', 60), retain=True)
                row['handle'] = handle
                row['submitted'] = {'success': True, 'batch_key': key, 'epoch': self.epoch}
            except Exception as exc:
                if row['handle'] is not None:
                    batch.cancel(row['handle'])
                row['submitted'] = error(type(exc).__name__, str(exc))
            return row['submitted']
        if row is None:
            return error('unknown_batch', 'Batch key is unknown in this connection')
        if operation == 'release' and row['released']:
            return {'success': True, 'released': True}
        if row['released']:
            return error('batch_released', 'Batch receipt was released')
        if row['handle'] is None:
            return row['submitted']
        if operation == 'cancel':
            batch.cancel(row['handle'])
        if operation == 'release':
            batch.release(row['handle'])
            row['released'] = True
            return {'success': True, 'released': True}
        return {'success': True, **batch.status(row['handle'])}

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        if threading.current_thread() is threading.main_thread():
            self._cleanup()

    def _watch_cleanup(self):
        return self._cleanup() if self._closed.is_set() else 0.25

    def _cleanup(self):
        from . import parallel_gui_batch as batch
        pending = False
        for row in self._batches.values():
            if row['released'] or row['handle'] is None:
                continue
            try:
                value = batch.status(row['handle'])
                if value['state'] in ('queued', 'starting', 'running'):
                    batch.cancel(row['handle'])
                    pending = True
                else:
                    batch.release(row['handle'])
                    row['released'] = True
            except ReferenceError:
                row['released'] = True
            except RuntimeError:
                pending = True
        return 0.02 if pending else None


def create_parallel_rpc():
    """Main connection setup. Default builds do not advertise this capability."""
    try:
        import _bpy
        enabled = _bpy._mixar_parallel_gui_no_gil
    except (ImportError, AttributeError):
        enabled = False
    return ParallelRPC() if enabled else None
