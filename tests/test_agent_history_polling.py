# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise sync polling with deterministic callback ordering."""

from types import SimpleNamespace
from unittest.mock import Mock

from mixar.modules.common.agent_history.core import sync as module


def test_backoff_stays_capped_during_long_outage():
    sync = module.ArchiveSync(None)
    sync.stop_event = Mock()
    sync._pause(2048)
    sync.stop_event.wait.assert_called_once_with(module.BACKOFF_MAX_SECONDS)


def test_late_reply_cannot_complete_a_later_poll(monkeypatch):
    client = SimpleNamespace(is_connected=True)
    sync = module.ArchiveSync(client)
    monkeypatch.setattr(sync, '_capture_scene_ids', lambda: True)
    monkeypatch.setattr(sync, '_pause', lambda failures: None)
    monkeypatch.setattr(sync, '_recovered', lambda: None)
    callbacks = []

    def send(method, params, callback, timeout):
        callbacks.append(callback)
        return len(callbacks)

    def wait(ready, request_id):
        if request_id == 1:
            return 'archive_sync_timeout'
        client.is_connected = False
        callbacks[0]({'version': 1, 'owner_id': 'stale'})
        assert not ready.is_set()
        callbacks[1]({'version': 1, 'owner_id': 'current'})

    client.send_request = send
    monkeypatch.setattr(sync, '_wait_reply', wait)
    sync._run()
    assert sync.owner == 'current'


def test_discovery_keeps_live_tabs_on_each_poll_and_rotates_old_ids(monkeypatch):
    past = ['old-%03d' % i for i in range(90)]
    monkeypatch.setattr(module.store, 'known_sessions', lambda owner: past + ['working'])
    sync = module.ArchiveSync(None)
    sync.owner = 'owner'
    sync.scene_ids = {'working': 'history'}
    pages = [sync._known_sessions() for _ in range(3)]
    assert all('working' in page and len(page) <= 32 for page in pages)
    assert set(past).issubset(set().union(*pages))
    sync.scene_ids = {'tab-%03d' % i: 'history' for i in range(48)}
    pages = [sync._known_sessions() for _ in range(6)]
    assert all(len(page) == len(set(page)) == 32 for page in pages)
    assert set().union(*pages) == set(past) | set(sync.scene_ids) | {'working'}


def test_capture_finishing_after_timeout_cannot_replace_live_sessions(monkeypatch):
    import sys

    callbacks = []
    dispatch = SimpleNamespace(run_on_main_thread=callbacks.append)
    monkeypatch.setitem(sys.modules, 'mixar.modules.space_mixie_chat.core.main_thread_executor', dispatch)
    monkeypatch.setitem(sys.modules, 'bpy', SimpleNamespace(data=SimpleNamespace(scenes=[])))
    monkeypatch.setitem(sys.modules, 'mixar.modules.operation_history.core.scene_key',
                        SimpleNamespace(get_scene_history_id=Mock()))
    monkeypatch.setattr(module, 'REQUEST_TIMEOUT', 0)
    sync = module.ArchiveSync(None)
    assert not sync._capture_scene_ids()
    sync.scene_ids = {'live': 'history'}
    callbacks[0]()
    assert sync.scene_ids == {'live': 'history'}


def test_unsaveable_session_cannot_starve_the_others(monkeypatch):
    """The server fills one budget per pull in request order; a session that never saves is re-sent."""
    ids = ['tab-%d' % i for i in range(5)]
    client = SimpleNamespace(is_connected=True)
    sync = module.ArchiveSync(client)
    sync.scene_ids = dict.fromkeys(ids)
    monkeypatch.setattr(sync, '_capture_scene_ids', lambda: True)
    monkeypatch.setattr(sync, '_notice', lambda *args, **kwargs: None)
    monkeypatch.setattr(sync, '_pause', lambda failures: None)
    monkeypatch.setattr(sync, '_recovered', lambda: None)
    monkeypatch.setattr(module.store, 'known_sessions', lambda owner: [])
    pending, saved, polls = set(ids), [], []

    def write(owner, packet, scene_id):
        if packet['session_id'] == 'tab-0':
            raise ValueError('archive_blob_corrupt')
        saved.append(packet['session_id'])
        pending.discard(packet['session_id'])

    def send(method, params, callback, timeout):
        polls.append(params['session_ids'])
        client.is_connected = len(polls) < 10
        # Each session owes one record as large as the whole budget.
        first = next(s for s in params['session_ids'] if s in pending)
        callback({'version': 1, 'owner_id': 'owner', 'sessions': [
            {'session_id': first, 'status': 'available', 'records': [{}]}]})
        return len(polls)

    client.send_request = send
    monkeypatch.setattr(module.store, 'write_batch', write)
    sync._run()
    assert saved == ids[1:]
    assert all(set(page) == set(ids) for page in polls)
