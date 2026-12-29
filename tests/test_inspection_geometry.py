# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Work bounds and geometric parity for detached inspections."""
import numpy as np
import pytest

from mixar.modules.space_mixie_chat.core import inspection_bounds as bounds


def snapshot(n, nested=False):
    uid = np.arange(1, n + 1, dtype='=u4')
    flags = np.full(n, bounds.MESH | bounds.GEOMETRY, '=u4')
    parents = uid - 1 if nested else np.zeros_like(uid)
    points = np.zeros((n, 8, 3), 'f')
    points[:, 4:, :2] = 1
    points[:, :, 0] += (uid - 1)[:, None] * 2
    points[:, :, 2] = -1
    return (np.stack((uid, parents, flags), 1).tobytes(),
            ''.join(f'obj{i}\0' for i in uid).encode(), points.tobytes(),
            np.stack((uid, np.ones_like(uid)), 1).tobytes(), b'')


@pytest.mark.parametrize("size", [30000, 300000])
def test_focused_projection_work_is_independent_of_file_size(size, monkeypatch):
    geometry = bounds.Geometry(snapshot(size))
    assert not geometry.candidates()
    hidden, shells, report, box = geometry.plan(dict(focus_objects=['obj1', 'obj1', 'absent']))
    assert len(hidden) == (size - 1) * 4 and not shells
    assert report['missing'] == ['absent'] and report['hidden'] == size - 1
    assert box == ([0, 0, -1], [1, 1, -1])
    calls = []
    project = bounds._pixels

    def counted(points, *args):
        calls.append(len(points))
        return project(points, *args)

    monkeypatch.setattr(bounds, '_pixels', counted)
    frame = np.array([[1, 1, -1], [1, -1, -1], [-1, -1, -1]], 'f')
    labels = geometry.project((np.eye(4, dtype='f'), frame, True), 640, 480)
    assert calls == [1]
    assert labels == [dict(name='obj1', n=1, x=480, y=120, w=320, h=240)]


def test_overlapping_named_roots_traverse_each_child_list_once():
    geometry = bounds.Geometry(snapshot(8000, nested=True))

    class Counting(dict):
        hits = 0

        def get(self, *args):
            self.hits += 1
            return super().get(*args)

    geometry.children = Counting(geometry.children)
    _, _, report, _ = geometry.plan(dict(focus_objects=geometry.names[:-1]))
    assert len(report['objects']) == geometry.children.hits == 8000


def test_spatial_queries_match_pairwise_including_tolerance_boundary():
    rng = np.random.default_rng(876)
    lo = rng.random((1024, 3))
    hi = lo + rng.random(lo.shape) / 12
    start = rng.random((411, 3))
    start[0] = hi[0] + .01
    end = start + rng.random(start.shape) / 12
    for eps, counts in ((.01, False), (0, True)):
        hits = ((start[:, None] - eps <= hi) & (lo - eps <= end[:, None])).all(2)
        assert np.array_equal(bounds._overlap(lo, hi, start, end, eps, counts=counts),
                              hits.sum(1) if counts else hits.any(1))
