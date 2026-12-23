# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Decal snapping must not enumerate a large scene's selection on each edit."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.paint.core.handlers import decal_handlers as handlers


class Object:
    def __init__(self, *, enabled=True, selected=True):
        self.original = self
        self.mp_decal = SimpleNamespace(
            enable_shrinkwrap=enabled, last_operator='', last_operator_pointer='',
        )
        self.select_get = Mock(return_value=selected)
        self.constraint = SimpleNamespace(type='SHRINKWRAP', mute=False)
        self.constraints = [self.constraint]
        self._matrix = Mock()
        self.matrix_writes = 0
        self.fail_matrix_write = False

    @property
    def matrix_world(self):
        return self._matrix

    @matrix_world.setter
    def matrix_world(self, value):
        assert self.constraint.mute
        if self.fail_matrix_write:
            raise RuntimeError('matrix is read-only')
        self._matrix = value
        self.matrix_writes += 1


class Context:
    """Fail if the handler tries to materialize the scene's selected objects."""
    def __init__(self):
        self.window_manager = SimpleNamespace(operators=[
            SimpleNamespace(bl_idname='TRANSFORM_OT_translate', as_pointer=lambda: 123),
        ])

    @property
    def selected_objects(self):
        pytest.fail('Full-scene selection enumeration during a depsgraph update')


@pytest.fixture
def context(monkeypatch):
    context = Context()
    monkeypatch.setattr(handlers, 'bpy', SimpleNamespace(
        context=context, types=SimpleNamespace(Object=Object),
    ))
    return context


def graph(*objects):
    return SimpleNamespace(
        view_layer=object(),
        id_type_updated=lambda kind: kind == 'OBJECT',
        updates=[SimpleNamespace(id=obj, is_updated_transform=True) for obj in objects],
    )


def test_ordinary_model_transform_never_enumerates_selection(context):
    mesh = Object(enabled=False)
    handlers.mpaint_decal_constraint_update(None, graph(mesh))
    assert mesh.matrix_writes == 0
    mesh.select_get.assert_not_called()


def test_material_only_update_does_not_iterate_graph(context):
    class MaterialGraph:
        def id_type_updated(self, kind):
            return False

        @property
        def updates(self):
            pytest.fail('Unrelated graph IDs must not be visited')

    handlers.mpaint_decal_constraint_update(None, MaterialGraph())


def test_evaluated_decal_writes_original_in_graph_view_layer(context):
    original = Object()
    evaluated = Object()
    evaluated.original = original
    depsgraph = graph(evaluated)
    handlers.mpaint_decal_constraint_update(None, depsgraph)
    assert original.matrix_writes == 1
    assert evaluated.matrix_writes == 0
    assert original.mp_decal.last_operator == 'TRANSFORM_OT_translate'
    assert original.mp_decal.last_operator_pointer == '123'
    original.select_get.assert_called_once_with(view_layer=depsgraph.view_layer)
    assert not original.constraint.mute


def test_only_selected_transform_updated_decals_snap(context):
    unselected, geometry_only, muted, decal = (
        Object(selected=False), Object(), Object(), Object(),
    )
    muted.constraint.mute = True
    depsgraph = graph(unselected, geometry_only, muted, decal, SimpleNamespace())
    depsgraph.updates[1].is_updated_transform = False
    handlers.mpaint_decal_constraint_update(None, depsgraph)
    assert [obj.matrix_writes for obj in (unselected, geometry_only, muted, decal)] == [0, 0, 0, 1]
    geometry_only.select_get.assert_not_called()


def test_same_operator_can_update_separate_decals_without_resnapping(context):
    first, second = Object(), Object()
    handlers.mpaint_decal_constraint_update(None, graph(first))
    handlers.mpaint_decal_constraint_update(None, graph(first, second))
    assert first.matrix_writes == second.matrix_writes == 1

    context.window_manager.operators[-1].as_pointer = lambda: 124
    handlers.mpaint_decal_constraint_update(None, graph(first, second))
    assert first.matrix_writes == second.matrix_writes == 2


def test_restored_object_stamp_is_honored_after_undo(context):
    decal = Object()
    handlers.mpaint_decal_constraint_update(None, graph(decal))
    # Undo replaces or restores object properties; no global pointer cache may
    # hide that this object still needs processing with the current operator.
    decal.mp_decal.last_operator_pointer = ''
    handlers.mpaint_decal_constraint_update(None, graph(decal))
    assert decal.matrix_writes == 2


def test_matrix_write_failure_restores_constraint(context):
    decal = Object()
    decal.fail_matrix_write = True
    handlers.mpaint_decal_constraint_update(None, graph(decal))
    assert decal.matrix_writes == 0
    assert not decal.constraint.mute


def test_non_transform_operator_does_not_read_updates(context):
    context.window_manager.operators[-1].bl_idname = 'OBJECT_OT_delete'
    handlers.mpaint_decal_constraint_update(None, None)
