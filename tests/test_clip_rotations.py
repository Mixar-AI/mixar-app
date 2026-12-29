# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Import conversion owns only the incoming action slot and preserves artist keys."""
from types import SimpleNamespace as NS
from unittest.mock import Mock
import sys

import pytest

from mixar.modules.hunyuan.core import clip_rotations as rotations


SOURCE = 'pose.bones["Arm"].rotation_quaternion'
DEST = 'pose.bones["Arm"].rotation_euler'
TARGETS = {SOURCE: (DEST, "ZYX", "Arm")}


def channels():
    return [NS(data_path=SOURCE, array_index=i,
               keyframe_points=[NS(co=(f, 0.0), interpolation="LINEAR") for f in (0.5, 2.5)])
            for i in range(4)]


def bind(own, other=()):
    bags = [NS(slot_handle=1, fcurves=own), NS(slot_handle=2, fcurves=other)]
    return NS(action_slot=NS(handle=1), action=NS(layers=[NS(strips=[NS(channelbags=bags)])]))


def test_only_the_requested_slot_gets_euler_channels(monkeypatch):
    own, foreign = channels(), channels()
    write = Mock()
    monkeypatch.setattr(rotations, "_write_rotation", write)
    rotations.add_euler_rotations(bind(own, foreign), TARGETS)
    write.assert_called_once_with(own, tuple(own), DEST, "ZYX", "Arm")
    assert write.call_args.args[0] is own


def test_partial_source_and_existing_euler_curves_are_left_alone(monkeypatch):
    write = Mock()
    monkeypatch.setattr(rotations, "_write_rotation", write)
    rotations.add_euler_rotations(bind(channels()[:3]), TARGETS)
    rotations.add_euler_rotations(bind(channels() + [NS(data_path=DEST)]), TARGETS)
    rotations.add_euler_rotations(bind(channels()), {})
    write.assert_not_called()


def test_only_euler_bones_are_adapted_and_escaped_paths_are_preserved():
    path = lambda prop: 'pose.bones["B\\"one"].' + prop
    bones = [NS(rotation_mode="QUATERNION"),
             NS(name='B"one', rotation_mode="YZX", path_from_id=path)]
    assert rotations.euler_targets(NS(pose=NS(bones=bones))) == {
        path("rotation_quaternion"): (path("rotation_euler"), "YZX", 'B"one')}


def test_sparse_samples_keep_subframes_and_bound_long_holds():
    curves = channels()
    assert list(rotations._frames(curves, True)) == [0.5, 2.5]
    assert list(rotations._frames(curves, False)) == [0.5, 1.5, 2.5]
    curves[0].keyframe_points.append(NS(co=(1_000_000, 1.0)))
    times = list(rotations._frames(curves, False))
    assert len(times) < 40 and times[-1] == 1_000_000


def test_compatible_conversion_uses_the_previous_euler(monkeypatch):
    curves = channels()
    for curve in curves:
        curve.evaluate = Mock(return_value=0.5)
    q = Mock()
    q.to_euler.side_effect = ["first", "second"]
    monkeypatch.setitem(sys.modules, "mathutils", NS(Quaternion=lambda components: q))
    assert list(rotations._euler_samples(curves, "YXZ", True)) == [(0.5, "first"), (2.5, "second")]
    q.to_euler.assert_called_with("YXZ", "first")


def test_failed_curve_creation_removes_partial_additions(monkeypatch):
    points = Mock()
    first = NS(keyframe_points=points, update=Mock())
    curves = Mock()
    curves.new.side_effect = [first, RuntimeError("cannot add curve")]
    prop = NS(enum_items={"LINEAR": NS(value=1)})
    frame = NS(bl_rna=NS(properties={"interpolation": prop}))
    monkeypatch.setitem(sys.modules, "bpy", NS(types=NS(Keyframe=frame)))
    monkeypatch.setattr(rotations, "_euler_samples", lambda *a: [(3.5, (1, 2, 3))])
    with pytest.raises(RuntimeError, match="cannot add curve"):
        rotations._write_rotation(curves, channels(), DEST, "ZYX", "Arm")
    points.foreach_set.assert_any_call("co", [3.5, 1])
    curves.remove.assert_called_once_with(first)
