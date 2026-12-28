# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from mixar.modules.texel_density.core import areas
sys.modules.setdefault("bpy_extras.mesh_utils", Mock())
from mixar.modules.texel_density.texel import props  # noqa: E402


class Array:
    """Mesh fixture that permits bulk reads only."""

    def __init__(self, **columns):
        self.columns = columns

    def __len__(self):
        return len(next(iter(self.columns.values())))

    def foreach_get(self, name, out):
        out[:] = np.asarray(self.columns[name]).ravel()


def test_blender_triangles_cover_a_concave_polygon_and_a_mirrored_triangle(monkeypatch):
    # A 3x3 square with a 1x2 notch, then an independent clockwise triangle.
    xy = [(0, 0), (3, 0), (3, 3), (2, 3), (2, 1), (1, 1), (1, 3), (0, 3),
          (0, 0), (0, 1), (1, 0)]
    loops = [(0, 1, 4), (0, 4, 5), (1, 2, 3), (1, 3, 4), (0, 5, 6), (0, 6, 7), (8, 9, 10)]
    mesh = NS(vertices=xy, polygons=[None, None], loops=xy, calc_loop_triangles=Mock(),
              attributes={".corner_vert": NS(data=Array(value=range(len(xy)))),
                          "position": NS(data=Array(vector=[(x, y, 0) for x, y in xy]))},
              loop_triangles=Array(loops=loops), loop_triangle_polygons=Array(value=[0] * 6 + [1]))
    obj = NS(data=mesh, matrix_world=NS(to_3x3=lambda: [[-2, 1, 0], [0, 3, 0], [0, 0, 1]]))
    monkeypatch.setattr(areas, "_TRIANGLE_BATCH", 2)
    world, uv = areas.face_areas(obj, np.asarray(xy) / 3)
    np.testing.assert_allclose(world, [42, 3])
    np.testing.assert_allclose(uv, [7 / 9, 0.5 / 9])
    mesh.calc_loop_triangles.assert_called_once()


@pytest.mark.parametrize(("unit", "factor"), [("0", 1), ("1", 100), ("2", 2.54), ("3", 30.48)])
def test_density_keeps_degenerate_rows_and_converts_units(unit, factor):
    uv = np.array([0.25, 1, 0])
    result = areas.density_rows(np.array([4, 0, 2]), uv, 10.24, unit)
    np.testing.assert_allclose(result[:, 0], np.array([2.56, 0.0001, 0.0001]) * factor)
    np.testing.assert_array_equal(result[:, 1], uv)


@pytest.fixture
def recalc(monkeypatch):
    timers = Mock()
    pending = set()
    timers.is_registered.side_effect = pending.__contains__
    timers.register.side_effect = lambda fn, **kw: pending.add(fn)
    timers.unregister.side_effect = pending.remove
    ctx = NS(scene=NS(td=NS(), session_uid=42))
    check = Mock()
    bpy = NS(context=ctx, app=NS(timers=timers), data=NS(images=[]), ops=NS(texel_density=NS(check=check)))
    prefs = NS(automatic_recalc=True)
    monkeypatch.setattr(props, "bpy", bpy)
    monkeypatch.setattr(props, "_recalc_scene_uid", None)
    monkeypatch.setattr(props.utils, "get_preferences", lambda: prefs)
    monkeypatch.setattr(props.utils, "get_texture_resolution", lambda: (512, 512))
    return ctx, timers, pending, prefs, check


def test_edits_restart_delay_and_load_does_not_strand_timer(recalc):
    ctx, timers, pending, _, check = recalc
    props.change_texture_size(None, ctx)
    props.change_texture_size(None, ctx)
    timers.unregister.assert_called_once()
    assert timers.register.call_count == 2
    pending.clear()  # Blender cancels timers at load.
    props.change_texture_size(None, ctx)
    assert pending.pop()() is None
    check.assert_called_once_with()
    props.clear_runtime()


@pytest.mark.parametrize("cause", ["tab", "disabled", "poll", "teardown"])
def test_stale_or_unsafe_calculation_is_skipped(recalc, cause):
    ctx, _, pending, prefs, check = recalc
    props.change_texture_size(None, ctx)
    if cause == "tab":
        ctx.scene.session_uid += 1
    elif cause == "disabled":
        prefs.automatic_recalc = False
    elif cause == "poll":
        check.poll.return_value = False
    else:
        props.clear_runtime()
        assert not pending
    if pending:
        pending.pop()()
    check.assert_not_called()


def _operators(monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(props.__file__).with_name("core_td_operators.py")
    spec = importlib.util.spec_from_file_location(props.__package__ + "._density_test", path)
    module = importlib.util.module_from_spec(spec)
    bpy = Mock()
    bpy.types.Operator = object
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    spec.loader.exec_module(module)
    module.utils = Mock()
    return module


def test_check_reads_objects_without_selection_churn(monkeypatch):
    ops = _operators(monkeypatch)
    a, b = Mock(type="MESH", mode="OBJECT", override_library=None), Mock(type="MESH", mode="OBJECT", override_library=None)
    ctx = NS(scene=NS(td=NS()), selected_objects=[a, b], active_object=b)
    ops.utils.calculate_td_area_array.side_effect = [np.array([[1, 0.5]]), np.array([[4, 0.25]])]
    assert ops.TexelDensityCheck().execute(ctx) == {"FINISHED"}
    assert (ctx.scene.td.density, ctx.scene.td.uv_space) == ("2.000", "75.0000")
    assert not ops.bpy.ops.mock_calls
    assert ctx.active_object is b
    a.select_set.assert_not_called()
    b.select_set.assert_not_called()


def test_check_restores_edit_mode_on_failure(monkeypatch):
    ops = _operators(monkeypatch)
    active = Mock(type="MESH", mode="EDIT", override_library=None)
    ctx = NS(scene=NS(td=NS(selected_faces=False)), objects_in_mode=[active], active_object=active)
    ops.utils.calculate_td_area_array.side_effect = RuntimeError("mesh unavailable")
    with pytest.raises(RuntimeError, match="mesh unavailable"):
        ops.TexelDensityCheck().execute(ctx)
    assert [call.kwargs["mode"] for call in ops.bpy.ops.object.mode_set.call_args_list] == ["OBJECT", "EDIT"]


def test_set_without_uv_editor_leaves_mode_and_selection_alone(monkeypatch):
    ops = _operators(monkeypatch)
    op = ops.TexelDensitySet()
    op.report = Mock()
    ctx = NS(scene=NS(td=NS()), screen=NS(areas=[]), active_object=Mock(mode="EDIT"))
    assert op.execute(ctx) == {"CANCELLED"}
    assert not ops.bpy.ops.mock_calls
    ctx.active_object.select_set.assert_not_called()


def test_selected_faces_filters_partial_uv_selection(monkeypatch):
    ops = _operators(monkeypatch)
    mesh = NS(polygons=Array(select=[True, True, False], loop_start=[0, 3, 7]),
              loops=range(10), attributes={})
    np.testing.assert_array_equal(ops._selected_faces(mesh, False), [True, True, False])
    assert not ops._selected_faces(mesh, True).any()
    corners = [1, 1, 1, 1, 1, 0, 1, 1, 1, 1]
    mesh.attributes[".uv_select_vert"] = NS(data=Array(value=corners))
    np.testing.assert_array_equal(ops._selected_faces(mesh, True), [True, False, False])
