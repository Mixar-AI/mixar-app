# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Camera ownership, projection, cleanup and encoding across several angles."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from mixar.modules.scribble_mark.core import (
    feedback, feedback_navigation as nav, feedback_outline, feedback_views,
)


def record(name):
    images = Mock(preview=name + '-painted')
    images.painted.result.return_value = (b'raw', (name + '-data', 'image/png'))
    return NS(view='feedback:' + name, frame=name, images=images, marks=[],
              camera={'image_w': 640, 'image_h': 480}, matrix=[1.0]*16, info={},
              annotated=images.preview)


def views(*records):
    group = feedback_views.Views.__new__(feedback_views.Views)
    group.records = {v.view: v for v in records}
    group.owner = 'feedback:session'
    return group


def mark(index, view):
    return dict(pin=index, view=view.view, region=dict(anchor=(.5, .5)),
                resolved=dict(point=[1, 2, 3]))


def test_undo_and_retarget_only_redraw_affected_views(monkeypatch):
    first, back = record('front'), record('back')
    group = views(first, back)
    release = Mock()
    monkeypatch.setattr(feedback_views.freeze, 'release', release)
    a, b, c = mark(1, first), mark(2, back), mark(3, first)
    group.update([a, b, c])
    first.images.update.assert_called_once_with([a, c])
    back.images.update.assert_called_once_with([b])
    group.update([a, b])
    back.images.update.assert_called_once_with([b])
    group.update([mark(1, back), b])
    assert list(group.records) == [back.view]
    assert [args.args[0] for args in release.call_args_list] == ['front-painted', 'front']
    group.update([])
    assert group.records[back.view].marks == []
    group.release()
    assert release.call_count == 4


def test_projection_is_ephemeral_and_occlusion_never_renumbers(monkeypatch):
    first, back = record('front'), record('back')
    group = views(first, back)
    group.current_key = lambda rv: back.view
    m = mark(1, first)
    draft = NS(marks=[m, mark(2, back), dict(pin=3, view=first.view)],
               hidden=set(), images=group, stale=False)
    region = NS(width=600, height=300)
    monkeypatch.setattr(nav.projection, 'project_point', lambda *args: (120, 90))
    pins = list(nav.visible(draft, region, None))
    assert [p['pin'] for p in pins] == [1, 2]
    assert pins[0]['region']['anchor'] == (.2, .3)
    assert m['region']['anchor'] == (.5, .5)
    draft.hidden.add(1)
    assert list(nav.visible(draft, region, None)) == [draft.marks[1]]
    draft.hidden.clear()
    draft.stale = True
    assert list(nav.visible(draft, region, None)) == [draft.marks[1]]


def test_images_stay_paired_with_names_across_views_and_existing_attachments():
    first, second = record("front"), record("back")
    group = views(first, second)
    ref = NS(image_path='style', scribble_view='')
    a, b = [NS(image_path=v.annotated, scribble_view=group.owner) for v in (first, second)]
    scene = NS(mixie_chat_pending_attachments=[ref, a, b])
    draft = NS(images=group, annotated=first.annotated, view=first.view)
    outgoing = feedback.outgoing(scene, draft)
    assert outgoing == [a, b, ref]
    encode = Mock(return_value=[('style-data', 'image/png')])
    result = group.encoded(outgoing, encode, None, None)
    assert [item[0] for item in result] == ['front-data', 'back-data', 'style-data']
    encode.assert_called_once_with([ref], None, None)
    assert not group.attach(scene, draft, limit=2)
    assert scene.mixie_chat_pending_attachments == [ref, a, b]


def test_outline_skips_the_internal_triangle_diagonal():
    xy = np.array([(0, 0), (10, 0), (10, 10), (0, 10)])
    lines = feedback_outline._boundary(xy, np.array([(0, 1, 2), (0, 2, 3)]))
    assert len(lines) == 8
    assert all(np.linalg.norm(b-a) == 10 for a, b in lines.reshape(-1, 2, 2))


@pytest.mark.parametrize("event", ["MIDDLEMOUSE", "WHEELUPMOUSE", "TRACKPADPAN", "TRACKPADZOOM"])
def test_native_navigation_is_passed_through_between_strokes(feedback_modal, event):
    m = feedback_modal
    m.op.draft.images = NS(request='pending')
    m.op.draft.hover_target = 'hover'
    assert m.handle(NS(type=event, value='PRESS', mouse_x=150, mouse_y=80)) == {'PASS_THROUGH'}
    assert not m.op.draft.hover_target
    m.op.draft.drop_empty_tap.assert_called_once_with(m.ctx.scene)
