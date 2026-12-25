# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pointer and geometry invariants for the viewport feedback bar."""
from types import SimpleNamespace as NS

import pytest

from mixar.modules.scribble_mark.core.feedback_bar import Bar, Layout, contains


def example(count=5):
    return NS(bar=Bar(), before=False, writing=False, previous='old', prior=['object'],
              adjust=[], active=count, text=['']*(count+1), camera=dict(image_h=720),
              marks=[dict(region=dict(anchor=(.6, .2)))]*count)


def center(rect):
    x, y, w, h = rect
    return x+w/2, y+h/2


def point(layout, name):
    item = next(i for i in layout.items + layout.rows if i.action == name)
    return center(item.rect)


@pytest.mark.parametrize('width,height,scale', [(480, 245, 2), (1440, 800, 1), (2800, 1800, 2)])
@pytest.mark.parametrize('position', [None, (0, -50), (5000, 5000), (700, 370)])
@pytest.mark.parametrize('mode', ['TOOLS', 'COMMENTS', 'before', 'writing'])
def test_controls_stay_reachable_and_agree_with_hit_testing(width, height, scale, position, mode):
    d = example(8)
    d.bar.position = position
    if mode in {'before', 'writing'}:
        setattr(d, mode, True)
    else:
        d.bar.menu = mode
    layout = Layout(d, width, height, scale, True)
    for action, rect in layout.items + layout.rows:
        x, y, w, h = rect
        assert 0 <= x < x+w <= width
        assert 0 <= y < y+h <= height
        assert layout.hit(center(rect)) == action
    if mode == 'COMMENTS':
        assert len(layout.rows) == 10
    if mode == 'TOOLS':
        assert [i.action for i in layout.rows] == [
            'point', 'move', 'outline', 'keep', 'WRITE', 'COMPARE', 'ADJUST']


def test_review_avoids_covering_pins_if_space_is_available():
    d = example()
    d.bar.menu = 'COMMENTS'
    layout = Layout(d, 1400, 720, 1, True)
    assert not contains(layout.popup, (840, 144))


def test_outside_press_closes_review_without_drawing_or_sending():
    d = example()
    d.bar.menu = 'COMMENTS'
    layout = Layout(d, 1400, 720, 1, True)
    events = []
    click = NS(type='LEFTMOUSE', value='PRESS')
    assert d.bar.pointer(layout, click, (10, 10), events.append)
    assert not d.bar.menu and not events
    assert not d.bar.pointer(layout, click, (10, 10), events.append)


def test_send_needs_press_and_release_on_the_same_button():
    d = example()
    layout = Layout(d, 1400, 720, 1, False)
    assert all(item.action != 'VOICE' for item in layout.items)
    events = []
    for source, destination in [('UNDO', 'SEND'), ('SEND', 'DISCARD'), ('SEND', 'SEND')]:
        for value, target in [('PRESS', source), ('RELEASE', destination)]:
            event = NS(type='LEFTMOUSE', value=value)
            assert d.bar.pointer(layout, event, point(layout, target), events.append)
    assert events == ['SEND']


def test_grip_tracks_pointer_without_jumping_and_releases_the_pointer():
    d = example()
    layout = Layout(d, 1400, 720, 1, True)
    start = point(layout, 'GRIP')
    end = (start[0]+20, start[1]+140)
    events = []
    for kind, value, pos in [('LEFTMOUSE', 'PRESS', start), ('MOUSEMOVE', 'NOTHING', end),
                             ('LEFTMOUSE', 'RELEASE', end)]:
        assert d.bar.pointer(layout, NS(type=kind, value=value), pos, events.append)
    assert point(Layout(d, 1400, 720, 1, True), 'GRIP') == end
    assert not d.bar.drag and not events
