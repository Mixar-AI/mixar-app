# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""Adapt new glTF quaternion tracks to the receiving rig's Euler channels."""

from math import ceil

from mixar.modules.common.utils.animation import bound_channelbags


_EULER_MODES = frozenset(("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"))


def euler_targets(rig):
    """Resolve escaped RNA paths once per rig, outside the per-clip loop."""
    return {
        bone.path_from_id("rotation_quaternion"): (
            bone.path_from_id("rotation_euler"), bone.rotation_mode, bone.name,
        )
        for bone in getattr(getattr(rig, "pose", None), "bones", ())
        if bone.rotation_mode in _EULER_MODES
    }


def _frames(channels, stepped):
    """Keep fractional keys. Sample between sparse keys for multi-axis turns."""
    keys = sorted({float(point.co[0]) for curve in channels for point in curve.keyframe_points})
    for i, frame in enumerate(keys):
        if i and not stepped:
            start = keys[i - 1]
            # Dense motion capture needs no extra keys. Bound the work per gap
            # so a long hold cannot create millions of keyframes on import.
            steps = min(32, ceil(frame - start))
            for step in range(1, steps):
                yield start + (frame - start) * step / steps
        yield frame


def _euler_samples(channels, order, stepped):
    from mathutils import Quaternion

    previous = None
    for frame in _frames(channels, stepped):
        rotation = Quaternion(tuple(c.evaluate(frame) for c in channels))
        rotation.normalize()
        # Use Blender's compatible Euler conversion across the +/- pi seam.
        previous = rotation.to_euler(order, previous) if previous is not None else rotation.to_euler(order)
        yield frame, previous


def _write_rotation(curves, channels, path, order, group):
    import bpy

    stepped = all(point.interpolation == 'CONSTANT'
                  for curve in channels for point in curve.keyframe_points)
    values = [[], [], []]
    for frame, rotation in _euler_samples(channels, order, stepped):
        for coords, angle in zip(values, rotation):
            coords.extend((frame, angle))
    count = len(values[0]) // 2
    if not count:
        return
    kinds = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items
    interpolation = [kinds["CONSTANT" if stepped else "LINEAR"].value] * count
    added = []
    try:
        for index, coords in enumerate(values):
            curve = curves.new(path, index=index, group_name=group)
            added.append(curve)
            points = curve.keyframe_points
            points.add(count)
            points.foreach_set("co", coords)
            points.foreach_set("interpolation", interpolation)
            curve.update()
    except Exception:
        for curve in reversed(added):
            curves.remove(curve)
        raise


def add_euler_rotations(binding, targets):
    """Add missing Euler channels on the incoming slot only.

    Keep the source quaternions and any existing Euler animation. Changing
    the pose bone's rotation mode would silence its earlier hand-keyed clips.
    """
    if not targets:
        return
    for bag in bound_channelbags(binding):
        by_path = {}
        existing = set()
        for curve in bag.fcurves:
            path = curve.data_path
            if path in targets:
                by_path.setdefault(path, {})[curve.array_index] = curve
            elif path.endswith(".rotation_euler"):
                existing.add(path)
        for source, parts in by_path.items():
            path, order, group = targets[source]
            if path in existing or parts.keys() != {0, 1, 2, 3}:
                continue
            channels = tuple(parts[i] for i in range(4))
            _write_rotation(bag.fcurves, channels, path, order, group)
