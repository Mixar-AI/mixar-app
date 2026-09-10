# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Protocol ownership tests. Native execution is covered separately in GUI QA."""
import importlib.util
import sys
import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS

import pytest


@pytest.fixture
def rig(monkeypatch):
    root = Path(__file__).parents[1]
    package = '_parallel_rpc_test'
    for name in (package, package+'.core'):
        module = ModuleType(name)
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)

    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    constants = load(package+'.constants', root/'constants.py')
    main = threading.get_ident()
    posted, replies, timers, submissions, cancellations, releases = [], [], [], [], [], []
    scene = NS(mixie_session_id='active', state=constants.SessionState.BUSY)
    states = {}

    def submit(scripts, **kwargs):
        assert threading.get_ident() == main
        assert kwargs['retain'] is True
        if scripts == 'reject':
            raise ValueError('invalid scripts')
        handle = len(submissions)+1
        submissions.append(scripts)
        states[handle] = 'running'
        return handle

    def cancel(handle):
        cancellations.append(handle)

    def release(handle):
        if states[handle] == 'running':
            raise RuntimeError('live handle')
        releases.append(handle)

    batch = NS(submit=submit, cancel=cancel, release=release,
               status=lambda handle: {'state': states[handle], 'receipt': {'handle': handle}})
    monkeypatch.setitem(sys.modules, package+'.core.parallel_gui_batch', batch)
    session = NS(SessionManager=NS(get_state=lambda s: s.state,
                                   get_session_id=lambda s: getattr(s, 'mixie_session_id', '')))
    monkeypatch.setitem(sys.modules, package+'.core.session', session)
    monkeypatch.setitem(sys.modules, 'mixar.modules.common.utils.main_thread_callbacks', NS(submit=posted.append))
    monkeypatch.setitem(sys.modules, 'bpy', NS(context=NS(scene=scene), app=NS(timers=NS(register=lambda cb, **kw: timers.append(cb)))))
    monkeypatch.setitem(sys.modules, '_bpy', NS(_mixar_parallel_gui_no_gil=True))
    module = load(package+'.core.parallel_rpc', root/'core/parallel_rpc.py')
    bridge = module.create_parallel_rpc()
    bridge.client = NS(queue_response=lambda rid, value: replies.append((rid, value)))
    params = {'epoch': bridge.epoch, 'batch_key': 'asset', 'scene_session_id': 'active', 'scripts': [{'source': 'pass'}]}

    def call(op, value=None):
        return bridge._handle('blender.parallel.'+op, params if value is None else value)

    return NS(**locals())


def test_concurrent_retries_commit_once_and_preserve_original_ack(rig):
    r = rig
    threads = [threading.Thread(target=r.bridge.queue, args=('blender.parallel.submit', r.params, i)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert not r.submissions
    # Caller mutation after enqueue cannot change the accepted JSON snapshot.
    r.params['scripts'][0]['source'] = 'changed after enqueue'
    for callback in r.posted:
        callback()
    assert r.submissions == [[{'source': 'pass'}]]
    assert {rid for rid, _ in r.replies} == set(range(10))
    assert all(value == r.replies[0][1] for _, value in r.replies)
    assert r.call('submit')['error']['code'] == 'batch_key_conflict'


def test_release_tombstone_and_failed_submission_never_replay(rig):
    r = rig
    accepted = r.call('submit')
    key = {k: r.params[k] for k in ('epoch', 'batch_key')}
    with pytest.raises(RuntimeError, match='live handle'):
        r.call('release', key)
    r.scene.state = r.constants.SessionState.OFFLINE
    assert r.call('submit') == accepted
    r.states[1] = 'finished'
    assert r.call('release', key)['released']
    assert r.call('release', key)['released']
    assert r.releases == [1]
    assert r.call('submit')['error']['code'] == 'batch_released'
    r.scene.state = r.constants.SessionState.BUSY
    bad = dict(r.params, batch_key='bad', scripts='reject')
    first = r.call('submit', bad)
    assert first['error']['code'] == 'ValueError'
    assert r.call('submit', bad) == first
    assert len(r.submissions) == 1


def test_session_epoch_and_bounded_history_admission(rig, monkeypatch):
    r = rig
    with pytest.raises(ValueError, match='epoch'):
        r.call('submit', dict(r.params, epoch='stale'))
    assert r.call('submit', dict(r.params, scene_session_id='other'))['error']['code'] == 'scene_session_inactive'
    del r.scene.mixie_session_id
    assert r.call('describe', {})['scene_session_id'] == ''
    assert r.call('submit')['error']['code'] == 'scene_session_inactive'
    assert not r.submissions
    r.scene.mixie_session_id = 'active'
    monkeypatch.setattr(r.module, 'PARALLEL_RPC_MAX_KEYS', 1)
    assert r.call('submit')['success']
    assert r.call('submit', dict(r.params, batch_key='second'))['error']['code'] == 'history_full'
    assert len(r.submissions) == 1


def test_queue_overflow_notifications_and_disconnect_before_dispatch(rig, monkeypatch):
    r = rig
    monkeypatch.setattr(r.module, 'PARALLEL_RPC_MAX_PENDING', 1)
    assert r.bridge.queue('blender.parallel.submit', r.params, None)['error']['code'] == 'request_id_required'
    assert not r.posted
    assert r.bridge.queue('blender.parallel.submit', r.params, 0) is None
    assert r.bridge.queue('blender.parallel.submit', r.params, 1)['error']['code'] == 'queue_full'
    r.bridge.close()
    r.posted[0]()
    assert r.replies[0][0] == 0 and r.replies[0][1]['error']['code'] == 'connection_closed'
    assert not r.submissions
    assert r.bridge._pending == r.bridge._bytes == 0
    assert r.bridge.queue('blender.parallel.submit', r.params, 2)['error']['code'] == 'connection_closed'


def test_disconnect_keeps_live_ownership_until_terminal_then_releases(rig):
    r = rig
    assert r.call('submit')['success']
    thread = threading.Thread(target=r.bridge.close)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and not r.cancellations
    assert not r.posted
    assert r.timers[0]() == 0.02
    assert r.cancellations == [1] and not r.releases and len(r.timers) == 1
    r.states[1] = 'finished'
    assert r.timers[0]() is None
    assert r.releases == [1]
    r.bridge.close()
    assert r.releases == [1]


def test_queue_failure_restores_capacity_and_default_runtime_has_no_capability(rig, monkeypatch):
    r = rig
    def fail(_):
        raise RuntimeError('pump stopped')
    monkeypatch.setattr(r.module, 'post_main', fail)
    assert r.bridge.queue('blender.parallel.submit', r.params, 0)['error']['code'] == 'queue_unavailable'
    assert r.bridge._pending == r.bridge._bytes == 0 and not r.submissions
    monkeypatch.setitem(sys.modules, '_bpy', NS(_mixar_parallel_gui_no_gil=False))
    assert r.module.create_parallel_rpc() is None
