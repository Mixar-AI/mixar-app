# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure-Python tests for agent_tools._common._resolve_mesh_objects."""

import types

from paint_agent_fixture import load_paint_common


def _mesh(name):
    return types.SimpleNamespace(name=name, type="MESH", children_recursive=[])


class _FakeObjects:
    """Mimics bpy.data.objects: iterable plus .get(name)."""

    def __init__(self, objs):
        self._objs = list(objs)
        self._by_name = {o.name: o for o in objs}

    def __iter__(self):
        return iter(self._objs)

    def get(self, name):
        return self._by_name.get(name)


def _load_common(*, selected=None, active=None, scene_objs=None, data_objs=None):
    fake_bpy = types.SimpleNamespace(
        context=types.SimpleNamespace(
            selected_objects=list(selected or []),
            active_object=active,
            scene=types.SimpleNamespace(objects=list(scene_objs or [])),
        ),
        data=types.SimpleNamespace(objects=_FakeObjects(data_objs or [])),
    )
    return load_paint_common(fake_bpy)


def test_selection_helpers_keep_their_own_context():
    a, b = _mesh("A"), _mesh("B")
    first = _load_common(selected=[a], active=a)
    second = _load_common(selected=[b], active=b)
    assert first._selection_snapshot() == ("A", ["A"], "OBJECT")
    assert second._selection_snapshot() == ("B", ["B"], "OBJECT")


def test_resolve_targets_empty_context_resolves_nothing():
    """No selection + no active object resolves NO targets — the tool call
    must fail (callers report "No mesh objects found") instead of silently
    targeting every mesh in the scene."""
    in_scene = [_mesh("A"), _mesh("B")]
    other_scene_only = _mesh("C")
    common = _load_common(
        selected=[],
        active=None,
        scene_objs=in_scene,
        data_objs=in_scene + [other_scene_only],
    )
    targets, missing = common._resolve_mesh_objects()
    assert targets == []
    assert missing == []


def test_resolve_targets_named_uses_data_lookup():
    """Explicit names still resolve through bpy.data.objects.get, with misses reported."""
    a = _mesh("A")
    c = _mesh("C")
    common = _load_common(
        scene_objs=[a],
        data_objs=[a, c],
    )
    targets, missing = common._resolve_mesh_objects(["C", "Z"])
    assert sorted(o.name for o in targets) == ["C"]
    assert missing == ["Z"]


def test_resolve_targets_prefers_selection_over_scene():
    """A live selection wins over the scene-wide fallback."""
    a, b = _mesh("A"), _mesh("B")
    common = _load_common(
        selected=[a],
        scene_objs=[a, b],
        data_objs=[a, b],
    )
    targets, _ = common._resolve_mesh_objects()
    assert sorted(o.name for o in targets) == ["A"]
