# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later


"""The client paint tool validates all requested values before changing Blender state."""

from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

from mixar.modules.paint.core.agent_tools import _selection as selection, layer_params as params  # noqa: E402


@pytest.fixture
def layer():
    properties = {
        name: NS(enum_items={choice: object()})
        for name, choice in (("linked_blend_type", "MIX"), ("projection_type", "UV"),
                             ("projection_axis", "Z"), ("uv_extension", "CLIP"),
                             ("texcoord_type", "Generated"))
    }
    return NS(name="Original", bl_rna=NS(properties=properties))


@pytest.fixture
def request_target(monkeypatch, layer):
    target = NS(name="Target")
    mp = NS(active_layer_index=0, layers=[layer])
    node = NS(node_tree=NS(mp=mp))
    monkeypatch.setattr(params, "_resolve_single_paint_object", lambda name: target)
    monkeypatch.setattr(params, "_find_mpaint_node", lambda obj: node)
    monkeypatch.setattr(params, "_selection_snapshot", Mock(return_value=("Other", ["Other"], "EDIT")))
    monkeypatch.setattr(params, "_restore_selection", Mock())
    monkeypatch.setattr(params, "_activate_object", Mock())
    monkeypatch.setattr(params, "_apply_updates", Mock())
    return target


@pytest.mark.parametrize("invalid", [
    {"blend_type": "NOPE"}, {"linked_blend_type": "NOPE"}, {"projection_axis": "A"},
    {"projection_type": "NOPE"}, {"texcoord_type": "made-up"}, {"uv_extension": "NOPE"},
    {"scale": (1, 2)}, {"rotation": [1, None, 0]}, {"translation_x": float("inf")},
    {"uniform_scale": "oops"}, {"opacity": float("nan")}, {"uv_name": 1},
])
def test_mixed_invalid_request_never_mutates_or_activates(request_target, invalid):
    updates = {"name": "Half applied", "opacity": 0.25, **invalid}
    reply = params.set_paint_layer_parameters("Target", updates=updates)
    assert not reply["success"] and reply["error"]
    params._activate_object.assert_not_called()
    params._apply_updates.assert_not_called()
    params._selection_snapshot.assert_not_called()


def test_valid_request_keeps_case_sensitive_coordinates_and_the_callers_dict(layer):
    updates = {"blend_type": "mix", "scale": 2, "texcoord_type": "Generated",
               "rotation": [0, 1, 2], "translation_z": "4"}
    converted = params._validated_updates(layer, updates)
    assert converted == {"blend_type": "MIX", "scale": (2, 2, 2), "texcoord_type": "Generated",
                         "rotation": (0, 1, 2), "translation_z": 4}
    assert updates["blend_type"] == "mix" and updates["scale"] == 2
    assert params._as_vector3(iter([1, 2, 3])) == (1, 2, 3)


def test_no_activation_for_a_missing_layer(request_target):
    assert not params.set_paint_layer_parameters("Target", layer_index=3)["success"]
    params._activate_object.assert_not_called()


def test_restore_on_unexpected_setter_failure(request_target):
    params._apply_updates.side_effect = RuntimeError("setter")
    with pytest.raises(RuntimeError, match="setter"):
        params.set_paint_layer_parameters("Target", updates={"name": "Valid"})
    params._activate_object.assert_called_once_with(request_target)
    params._restore_selection.assert_called_once_with(("Other", ["Other"], "EDIT"))


class Objects(dict):
    active = None


class Object:
    def __init__(self, name, selected=False):
        self.name = name
        self.selected = selected
        self.mode = "OBJECT"
        self.calls = []

    def select_get(self):
        return self.selected

    def select_set(self, selected):
        self.calls.append(selected)
        self.selected = selected


class Context:
    def __init__(self, objects):
        self.view_layer = NS(objects=objects)

    @property
    def active_object(self):
        return self.view_layer.objects.active

    @property
    def selected_objects(self):
        return [o for o in self.view_layer.objects.values() if o.selected]

    @property
    def mode(self):
        return self.active_object.mode if self.active_object else "OBJECT"

    def mode_set(self, *, mode):
        self.active_object.mode = mode


@pytest.mark.parametrize("active", [True, False])
def test_only_changed_objects_receive_selection_writes(monkeypatch, active):
    objects = Objects(A=Object("A", True), B=Object("B", True), C=Object("C"), D=Object("D"))
    if active:
        objects.active = objects["A"]
        objects.active.mode = "EDIT"
    ctx = Context(objects)
    monkeypatch.setattr(selection, "bpy", NS(context=ctx, ops=NS(object=NS(mode_set=ctx.mode_set))))
    before = selection._selection_snapshot()
    selection._activate_object(objects["C"])
    assert ctx.active_object is objects["C"] and ctx.selected_objects == [objects["C"]]
    selection._restore_selection(before)
    assert selection._selection_snapshot() == before
    assert objects["D"].calls == []
    assert objects["A"].calls == objects["B"].calls == [False, True]
