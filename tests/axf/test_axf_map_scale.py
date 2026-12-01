# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Map Scale: an artist's size multiplier on an AxF material's maps, written into the
tile nodes (1000 / tile mm) in front of the AxF node, 1.0 = the scan's size."""

from pathlib import Path

import pytest

from mixar.modules.axf import constants as C

ROOT = Path(__file__).resolve().parents[2]
AXF = ROOT / "src/scripts/mixar/modules/axf"


class _Sock:
    def __init__(self, value=None, from_node=None):
        self.default_value = value
        self.links = [type("L", (), {"from_node": from_node})()] if from_node is not None else []
        self.is_linked = from_node is not None


class _Tile(dict):
    bl_idname, operation = "ShaderNodeVectorMath", 'MULTIPLY'

    def __init__(self, factor):
        super().__init__()
        self.inputs = [_Sock(), _Sock(tuple(factor))]


class _Inputs(dict):
    pass


def _material(idname, tiles: dict, scale=1.0):
    node = type("N", (), {})()
    node.bl_idname = idname
    node.inputs = _Inputs({name: _Sock(from_node=t) for name, t in tiles.items()})
    mat = type("M", (), {})()
    mat.node_tree = type("T", (), {"nodes": [node]})()
    mat.axf_map_scale = scale
    return mat


def _car_paint(scale=1.0):
    from mixar.modules.axf.core import map_scale

    flake = _Tile((1000 / 25.6, 1000 / 25.6, 0))
    coat = _Tile((1000 / 12.0, 1000 / 12.0, 0))
    map_scale.record_tile(flake, (25.6, 25.6))
    map_scale.record_tile(coat, (12.0, 12.0))
    return _material(C.NODE_IDNAME, {"Flake UV": flake, "Coat UV": coat}, scale), flake, coat


def test_scale_two_doubles_every_tile_and_one_restores_the_scan():
    from mixar.modules.axf.core import map_scale

    mat, flake, coat = _car_paint(2.0)
    assert map_scale.apply(mat) == 2
    assert flake.inputs[1].default_value[:2] == pytest.approx((1000 / 51.2,) * 2)
    assert coat.inputs[1].default_value[:2] == pytest.approx((1000 / 24.0,) * 2)
    assert [(k, now) for k, _s, now in map_scale.sizes(mat)] == [
        ("flakes", pytest.approx((51.2, 51.2))), ("coat", pytest.approx((24.0, 24.0)))]
    mat.axf_map_scale = 1.0
    map_scale.apply(mat)
    assert flake.inputs[1].default_value[:2] == pytest.approx((1000 / 25.6,) * 2)


def test_svbrdf_keeps_its_aspect():
    from mixar.modules.axf.core import map_scale

    tex = _Tile((1000 / 12.0, 1000 / 9.0, 0))
    mat = _material(C.SVBRDF_NODE_IDNAME, {"UV": tex}, 0.5)
    map_scale.apply(mat)                      # an older import: tile size derived from the factor
    assert tuple(tex[map_scale.PROP_TILE_MM]) == pytest.approx((12.0, 9.0))
    assert map_scale.sizes(mat)[0][2] == pytest.approx((6.0, 4.5))


def test_bake_follows_map_scale_and_import_records_the_scan_tile():
    from mixar.modules.axf.core import map_scale

    mat, _f, _c = _car_paint(3.0)
    assert map_scale.bake_tile_m(mat, 0.0256) == pytest.approx(0.0768)
    src = (AXF / "core/blender_import.py").read_text(encoding="utf-8")
    assert "record_tile(scale, size_mm)" in src
    bake = (AXF / "core/standard_bake.py").read_text(encoding="utf-8")
    assert 'job["tile_m"] = bake_tile_m(mat, job["tile_m"])' in bake


def test_slider_updates_the_nodes_and_placement_keeps_the_tile_nodes():
    props = (AXF / "ui/properties/axf_map_scale_props.py").read_text(encoding="utf-8")
    assert "bpy.types.Material.axf_map_scale = FloatProperty(" in props and "update=_on_scale" in props
    # Map placement rewires only the tile node's first input, so the scale survives it.
    fm = (AXF / "core/flake_mapping.py").read_text(encoding="utf-8")
    assert "targets.append(scale.inputs[0])" in fm
    panel = (AXF / "ui/panels/axf_material_panel.py").read_text(encoding="utf-8")
    assert 'row.prop(mat, "axf_map_scale", text="Map Scale")' in panel
    assert '"mixie.axf_map_scale_reset"' in panel
