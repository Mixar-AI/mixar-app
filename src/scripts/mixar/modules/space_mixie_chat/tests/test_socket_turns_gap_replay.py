# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frames released by a closed sequence gap render one per inbox pop, inside the drain budget."""
from types import SimpleNamespace
import pytest
from _open_run_support import _scene, clean_state, live_bpy  # noqa: F401
from test_socket_turns import env, event, started  # noqa: F401
from mixar.modules.space_mixie_chat.core import turn_events as events


def texts(env):
    return [p['content']['append'] for p in env.rendered if 'content' in p]


@pytest.fixture
def slow(env, monkeypatch):
    """Every render costs 10 ms of the 4 ms budget: one render per drain."""
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(events, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    apply = events._apply

    def slow_render(*args):
        clock.now += 0.01
        apply(*args)

    monkeypatch.setattr(events, '_apply', slow_render)
    return env


def buffer_gap(last):
    """Start the turn and park frames 1..last behind the missing frame 0."""
    started()
    for seq in range(1, last + 1):
        event(seq)
    events._drain()


def drain_all(limit=50):
    for count in range(1, limit + 1):
        if events._drain() is None:
            return count
    raise AssertionError('the inbox never emptied')


@pytest.mark.parametrize('stop', [False, True])
def test_slow_gap_replay_yields_to_stop(slow, stop):
    buffer_gap(2)
    event(0)
    assert events._drain() is not None
    assert events._turns['turn'].cursor == 0
    if stop:
        events.drop_scene(slow.scene.name)
    events._drain()
    assert events._drain() is None
    assert texts(slow) == (['0'] if stop else ['0', '1', '2'])
    assert slow.replay == [-1]


def test_gap_replay_stops_at_the_turn_end_and_leaves_nothing_queued(slow):
    started()
    event(1)
    event(2, {'type': 'turn_end', 'status': 'completed'})
    event(3)
    events._drain()
    event(0)
    drain_all()
    assert [p.get('type') or p['content']['append'] for p in slow.rendered] == ['0', '1', 'turn_end']
    turn = events._turns['turn']
    assert turn.complete and not turn.pending
    assert not events._inbox and events._inbox_bytes == 0


def test_a_turn_retired_while_its_frame_is_requeued_renders_nothing_more(slow):
    buffer_gap(3)
    event(0)
    events._drain()
    assert texts(slow) == ['0'] and events._inbox['sid']
    events._turns.pop('turn')  # completed-history eviction, or a reopened transcript
    assert drain_all() == 1
    assert texts(slow) == ['0']
    assert not events._inbox and events._inbox_bytes == 0


def test_reopen_discards_the_requeued_frame_without_skewing_the_byte_budget(slow):
    buffer_gap(3)
    event(0)
    events._drain()
    events.reopen(slow.scene)
    assert not events._inbox and events._inbox_bytes == 0
    assert events._drain() is None
    assert texts(slow) == ['0']


def test_a_network_duplicate_of_the_requeued_frame_renders_once(slow):
    buffer_gap(2)
    event(0)
    events._drain()
    event(1)  # replay overlap lands behind the requeued copy
    event(2)
    drain_all()
    assert texts(slow) == ['0', '1', '2']
    assert events._inbox_bytes == 0


def test_the_end_notice_stays_behind_the_released_frames(slow):
    buffer_gap(2)
    event(0)
    events.handle_turn_notification('agent.turn.ended', {
        'session_id': 'sid', 'turn_id': 'turn', 'status': 'completed', 'last_seq': 2,
    })
    drain_all()
    assert texts(slow) == ['0', '1', '2']
    assert slow.replay == [-1]  # the end found its tail rendered: no second replay


def test_a_failing_render_is_not_requeued(slow, monkeypatch):
    buffer_gap(2)
    render = events._apply

    def failing(scene, turn, payload):
        if payload['content']['append'] == '1':
            raise RuntimeError('render failed')
        render(scene, turn, payload)

    monkeypatch.setattr(events, '_apply', failing)
    event(0)
    assert drain_all() == 2
    assert texts(slow) == ['0']
    assert events._turns['turn'].cursor == 0 and not events._inbox


def test_another_tab_is_served_between_released_frames(slow, live_bpy):
    other = _scene(name='Other', session_id='sid2')
    other.mixie_run_open, other.mixie_run_id = True, 'run'
    live_bpy.data.scenes.append(other)
    events.bind(other)
    events.handle_turn_notification('agent.turn.started', {
        'session_id': 'sid2', 'turn_id': 'other', 'run_id': 'run'})
    buffer_gap(4)
    event(0)
    for seq in range(2):
        events.handle_turn_notification('agent.turn.event', {
            'session_id': 'sid2', 'turn_id': 'other', 'seq': seq,
            'event': {'bubble_id': 'b', 'content': {'append': f'other{seq}'}}})
    drain_all()
    order = texts(slow)
    # Tabs alternate: the other tab never waits for all five released frames.
    assert {'other0', 'other1'} <= set(order[:4])
    assert [t for t in order if not t.startswith('other')] == ['0', '1', '2', '3', '4']
