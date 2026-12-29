# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Background archive transport. Never perform filesystem I/O on the WS/UI thread."""
import errno
import logging
import re
import threading
import time

from mixar.modules.common.i18n import n_

from ..constants import (
    BACKOFF_MAX_SECONDS, DISCOVERY_SECONDS, MAX_SYNC_SESSIONS, POLL_SECONDS,
    REPLY_WAIT_SECONDS, REQUEST_TIMEOUT, SYNC_NOTICE_ID,
)
from . import blobs, store

# Retried automatically; a toast would only restate the connection indicator.
TRANSIENT = ('archive_sync_timeout', 'archive_sync_unavailable')
_CODE = re.compile(r'[a-z_]{1,64}')


def _reason(exc):
    """The store's fixed failure code; never exception text that could carry data."""
    text = str(exc)
    return text if _CODE.fullmatch(text) else type(exc).__name__


class ArchiveSync:
    def __init__(self, client):
        self.client = client
        self.stop_event = threading.Event()
        self.owner = None
        self.scene_ids = {}
        self.last_error = None
        self.thread = None
        self.discovery_offset = 0
        self._discovery_owner = None
        self._discovery_at = 0.0
        self._discovered = []
        self._served = {}  # sessions that received records, least recent first
        self._refiled = set()

    def _refile_claimed(self, owner, claimed):
        """Re-file archives of guests this account claimed (``claimed_owner_ids``).

        The sign-in re-files them at claim time; a 4.3.x desktop did not, so
        its guest archives fail every later batch of that session for good.
        Once per guest id; any owner the server did not name still fails closed.
        """
        if not isinstance(claimed, list):
            return
        fresh = [guest for guest in claimed
                 if isinstance(guest, str) and guest != owner and guest not in self._refiled]
        self._refiled.update(fresh)
        for guest in fresh:
            try:
                store.reassign_owner(guest, owner)
            except Exception as exc:
                logging.getLogger(__name__).warning('Agent archive: claimed guest re-file failed (%s)', _reason(exc))

    def _known_sessions(self):
        """Keep active tabs immediate; discover older archives at a bounded rate."""
        now = time.monotonic()
        if self.owner and (self.owner != self._discovery_owner or now >= self._discovery_at):
            self._discovered = sorted(set(store.known_sessions(self.owner)))
            self._discovery_owner = self.owner
            self._discovery_at = now + DISCOVERY_SECONDS
        live = sorted(self.scene_ids)
        older = [s for s in self._discovered if s not in self.scene_ids] if self.owner else []
        # Keep live tabs on every page whenever there is room for discovery.
        # At capacity rotate the entire list so neither group can starve.
        if len(live) >= MAX_SYNC_SESSIONS:
            older = live + older
            live = []
        slots = MAX_SYNC_SESSIONS - len(live)
        if len(older) <= slots:
            return live + older
        start = self.discovery_offset % len(older)
        self.discovery_offset = (start + slots) % len(older)
        page = older[start:start + slots]
        return live + page + older[:slots - len(page)]

    def _poll_order(self):
        """Put sessions that recently received records behind the others.

        The server fills one byte budget per pull in the order we ask. A session
        that can never be saved is re-sent every time, so at a fixed position it
        would use up that budget and starve every session listed after it.
        """
        turn = {session: i for i, session in enumerate(self._served)}
        return sorted(self._known_sessions(), key=lambda session: turn.get(session, -1))

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name='MixarAgentArchive')
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    def _notice(self, code, level=logging.WARNING, reason=None):
        if code == self.last_error:
            return
        self.last_error = code
        if reason:
            logging.getLogger(__name__).log(level, 'Agent archive: %s (%s)', code, reason)
        else:
            logging.getLogger(__name__).log(level, 'Agent archive: %s', code)
        if code in TRANSIENT:
            return
        bodies = {
            'archive_sync_rejected': n_('The server rejected the history sync request. Update the app and backend, then reconnect.'),
            'archive_owner_changed': n_('History sync stopped because the signed-in account changed. Reconnect to resume.'),
            'archive_gap': n_('Some history is no longer available from the server. The missing range is marked in the archive.'),
            'archive_blocked': n_('The server history buffer is full. Saved records are being acknowledged so sync can continue.'),
            'archive_disk_full': n_('History could not be saved because the disk is full. Free disk space; saving will retry automatically.'),
            'archive_permission_denied': n_('History could not be saved because folder access was denied. Check the app’s filesystem permissions.'),
            'archive_write_failed': n_('History could not be saved locally. Existing records are preserved; saving will retry automatically.'),
            'archive_validation_failed': n_('History failed an archive integrity or identity check. Existing records are preserved; the failed batch was not acknowledged.'),
        }
        from mixar.modules.common.notifications import get_notification_store
        get_notification_store().push('warning', n_('Agent history needs attention'),
            body=bodies.get(code, bodies['archive_write_failed']), id=SYNC_NOTICE_ID)

    def _recovered(self):
        self.last_error = None
        # A replacement sync worker must also clear its predecessor's warning.
        from mixar.modules.common.notifications import get_notification_store
        get_notification_store().dismiss(SYNC_NOTICE_ID)

    def _capture_scene_ids(self):
        from mixar.modules.space_mixie_chat.core.main_thread_executor import run_on_main_thread
        ready = threading.Event()
        captured = []

        def collect():
            try:
                import bpy
                from mixar.modules.operation_history.core.scene_key import get_scene_history_id
                mapping = {}
                for scene in bpy.data.scenes:
                    session = getattr(scene, 'mixie_session_id', '')
                    # Private worker scenes use agentlane:<token>, not chat IDs.
                    # They are archived under their parent conversation already.
                    try:
                        store.valid_id(session)
                    except ValueError:
                        continue
                    mapping[session] = get_scene_history_id(scene)
                captured.append(mapping)
            finally:
                ready.set()  # run_on_main_thread swallows exceptions; never leave the waiter hanging.
        run_on_main_thread(collect)
        # A callback dropped before registration (shutdown, timer failure) is
        # indistinguishable from a slow main thread; the poll loop simply retries.
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while not ready.is_set():
            if self.stop_event.is_set() or time.monotonic() >= deadline:
                return False
            ready.wait(min(0.25, max(0.0, deadline - time.monotonic())))
        if not captured or self.stop_event.is_set():
            return False
        self.scene_ids = captured[0]
        return True

    def _drop_request(self, request_id):
        lock = getattr(self.client, '_pending_lock', None)
        if lock is None:
            return
        with lock:
            self.client._pending_callbacks.pop(request_id, None)
            self.client._pending_deadlines.pop(request_id, None)

    def _wait_reply(self, ready, request_id):
        """Wait for the reply as long as its connection lives; never re-request.

        Returns the failure code, or None once the reply is in. Abandoning a
        slow reply on a timer used to re-queue the same multi-megabyte batch
        behind the one still in flight, starving pings and tool replies.
        """
        started = time.monotonic()
        while not ready.wait(1.0):
            if self.stop_event.is_set() or not self.client.is_connected:
                self._drop_request(request_id)
                return 'archive_sync_disconnected'
            if time.monotonic() - started >= REPLY_WAIT_SECONDS:
                self._drop_request(request_id)
                return 'archive_sync_timeout'
        return None

    def _pause(self, failures):
        """Poll interval, doubling after consecutive failures so a broken fetch
        cannot become a two-second loop of repeated multi-megabyte downloads."""
        delay = POLL_SECONDS
        for _ in range(failures):
            if not delay or delay >= BACKOFF_MAX_SECONDS:
                break
            delay *= 2
        self.stop_event.wait(min(delay, BACKOFF_MAX_SECONDS))

    def _run(self):
        acknowledgements = []
        failures = 0
        reference = bool(getattr(self.client, 'agent_history_blobs_by_reference', False))
        while not self.stop_event.is_set() and self.client.is_connected:
            if not self._capture_scene_ids():
                self.stop_event.wait(POLL_SECONDS)
                continue
            ready = threading.Event()
            reply = []

            # A timed-out callback may already be in flight on the socket thread.
            # Bind its own mailbox so it cannot wake the next poll.
            def received(value, reply=reply, ready=ready):
                reply.append(value)
                ready.set()

            params = {'acknowledgements': acknowledgements, 'session_ids': self._poll_order()}
            if reference:
                params['blobs'] = 'reference'
            try:
                request_id = self.client.send_request('agent.history_sync', params,
                    received, timeout=REPLY_WAIT_SECONDS)
            except Exception:
                self._notice('archive_sync_unavailable')
                failures += 1
                self._pause(failures)
                continue
            # No disk write is acknowledged until a subsequent successful pull.
            failure = self._wait_reply(ready, request_id)
            if failure == 'archive_sync_disconnected':
                # Normal teardown; the connection indicator already shows it.
                self._notice('archive_sync_unavailable', logging.INFO)
            elif failure:
                self._notice(failure)
            elif reply and isinstance(reply[0], dict) and reply[0].get('code') == -32020:
                self._notice('archive_sync_timeout')
            elif reply and isinstance(reply[0], dict) and reply[0].get('code') == -32601:
                return  # Older backend; leave existing client features available.
            elif reply and isinstance(reply[0], dict) and reply[0].get('code') == -32602:
                self._notice('archive_sync_rejected')
            elif not reply or not isinstance(reply[0], dict) or reply[0].get('version') != 1:
                self._notice('archive_sync_unavailable')
            else:
                if self.stop_event.is_set():
                    return
                result = reply[0]
                owner = result.get('owner_id')
                if self.owner and self.owner != owner:
                    self._notice('archive_owner_changed'); return
                self.owner = owner
                self._refile_claimed(owner, result.get('claimed_owner_ids'))
                acknowledgements = []
                healthy = True
                for packet in result.get('sessions', []):
                    try:
                        if packet.get('records'):
                            # Saved or not, it had its turn.
                            self._served.pop(packet['session_id'], None)
                            self._served[packet['session_id']] = None
                        if reference:
                            try:
                                blobs.materialize(packet, should_stop=self.stop_event.is_set)
                            except blobs.BlobUnavailable as exc:
                                # Keep what did arrive: records are contiguous, so
                                # acknowledging the prefix makes the next pull resume there.
                                healthy = False
                                packet = {**packet, 'records': (packet.get('records') or [])[:exc.index]}
                                self._notice('archive_sync_unavailable')
                                if not packet['records'] or self.stop_event.is_set():
                                    continue
                        if self.stop_event.is_set():
                            return
                        ack = store.write_batch(owner, packet, self.scene_ids.get(packet['session_id']))
                        if ack:
                            acknowledgements.append(ack)
                        if packet.get('status') != 'available':
                            healthy = False
                            self._notice('archive_blocked' if packet.get('status') == 'blocked' else 'archive_gap')
                    except OSError as exc:
                        healthy = False
                        code = ('archive_disk_full' if exc.errno in (errno.ENOSPC, errno.EDQUOT) else
                                'archive_permission_denied' if exc.errno in (errno.EACCES, errno.EPERM) else
                                'archive_write_failed')
                        self._notice(code)
                    except ValueError as exc:
                        healthy = False
                        self._notice('archive_validation_failed', reason=_reason(exc))
                    except Exception:
                        # No path, payload or exception text in logs or RPC replies.
                        healthy = False
                        self._notice('archive_write_failed')
                if healthy:
                    self._recovered()
            failures = 0 if self.last_error is None else failures + 1
            self._pause(failures)

    def read(self, params, request_id):
        def work():
            try:
                if not self.owner or params.get('owner_id') != self.owner:
                    result = {'status': 'unavailable'}
                else:
                    result = store.read(self.owner, params['session_id'],
                        message_id=params.get('message_id'), task_id=params.get('task_id'),
                        image_id=params.get('image_id'), limit=params.get('limit', 10),
                        roles=params.get('roles'), tools=params.get('tools'),
                        oldest_first=bool(params.get('oldest_first')),
                        offset=params.get('offset') or 0, max_chars=params.get('max_chars'))
            except Exception:
                result = {'status': 'unavailable'}
            if request_id and self.client.is_connected:
                self.client.queue_response(request_id, result)
        threading.Thread(target=work, daemon=True, name='MixarArchiveRead').start()
