# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""AxF maps at real size: the "AxF Real Size" UV map (each UV island rescaled to metres),
the scene's Unit Scale (models in mm / cm), and SVBRDF materials placed like car paints."""

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "src/scripts/mixar/modules/axf/core"


def _two_quad_mesh(gap_uv: bool):
    """Two unit quads side by side sharing an edge (vertices 1-2). gap_uv: the second quad's
    UVs are a separate island (a seam on the shared edge), else one continuous island."""
    face_start, face_total = [0, 4], [4, 4]
    loop_vert = [0, 1, 2, 3, 1, 4, 5, 2]
    uv_a = [(0, 0), (1, 0), (1, 1), (0, 1)]
    uv_b = [(1, 0), (2, 0), (2, 1), (1, 1)] if not gap_uv else [(5, 0), (6, 0), (6, 1), (5, 1)]
    return face_start, face_total, loop_vert, np.array(uv_a + uv_b, float)


def test_islands_follow_uv_seams():
    from mixar.modules.axf.core.real_size_uv import uv_islands

    fs, ft, lv, uv = _two_quad_mesh(gap_uv=False)
    assert len(set(uv_islands(fs, ft, lv, uv))) == 1
    fs, ft, lv, uv = _two_quad_mesh(gap_uv=True)
    assert len(set(uv_islands(fs, ft, lv, uv))) == 2


def _quad_tris(w, h, uv_w, uv_h, x0=0.0):
    world = np.array([[[x0, 0, 0], [x0 + w, 0, 0], [x0 + w, h, 0]], [[x0, 0, 0], [x0 + w, h, 0], [x0, h, 0]]])
    uv = np.array([[[0, 0], [uv_w, 0], [uv_w, uv_h]], [[0, 0], [uv_w, uv_h], [0, uv_h]]], float)
    return world, uv


def test_cad_islands_each_stretched_to_the_unit_square_get_their_own_scale():
    """A 0.5 x 0.2 m part and a 2 x 2 m part, each unwrapped to the full 0-1 square (as CAD
    exports do): one scale per material would make one of them 4-10x wrong."""
    from mixar.modules.axf.core.real_size_uv import island_scales, real_size_uvs

    w1, u1 = _quad_tris(0.5, 0.2, 1.0, 1.0)
    w2, u2 = _quad_tris(2.0, 2.0, 1.0, 1.0, x0=5.0)
    s = island_scales(np.concatenate([w1, w2]), np.concatenate([u1, u2]), np.array([0, 0, 1, 1]), 2)
    assert np.allclose(s[0], (0.5, 0.2)) and np.allclose(s[1], (2.0, 2.0))
    # Corner (1, 1) of each island lands at its real size in metres.
    out = real_size_uvs(np.array([[1.0, 1.0], [1.0, 1.0]]), np.array([0, 1]), np.array([0, 1]), s)
    assert np.allclose(out, [[0.5, 0.2], [2.0, 2.0]])


def test_island_without_area_takes_the_median_scale():
    from mixar.modules.axf.core.real_size_uv import island_scales

    w, u = _quad_tris(1.0, 1.0, 1.0, 1.0)
    flat = np.zeros_like(u)                                 # an island collapsed to a point
    s = island_scales(np.concatenate([w, w]), np.concatenate([u, flat]), np.array([0, 0, 1, 1]), 2)
    assert np.allclose(s[1], s[0]) and np.allclose(s[0], (1.0, 1.0))


def test_box_uvs_are_world_metres_on_the_dominant_axis():
    from mixar.modules.axf.core.real_size_uv import box_uvs_metres

    world = np.array([[0.0, 0.0, 0.0], [0.012, 0.009, 0.0]])
    uv = box_uvs_metres(world, np.array([[0, 0, 1.0]]), np.array([0, 1]), np.array([0, 0]))
    assert np.allclose(uv[1], (0.012, 0.009))               # one 12 x 9 mm SVBRDF tile


def test_unit_scale_reaches_every_mapping():
    """A CAD model in millimetres (Unit Scale 0.001) once got maps 1000x too small: the box
    projection, the UV measure and the baked flake UV all now work in metres."""
    box = (CORE / "box_projection.py").read_text(encoding="utf-8")
    assert "SCALE_VERSION = 2" in box and 'data_path = "unit_settings.scale_length"' in box
    assert "d.type = 'SCRIPTED'" in box and 'd.expression = "u"' in box       # simple driver: no Python
    assert "object_scale_group()\n    return _shared_group(GROUP_NAME" in box   # upgrades the nested group
    fm = (CORE / "flake_mapping.py").read_text(encoding="utf-8")
    assert "* scene_unit_scale()" in fm
    std = (CORE / "standard_flakes.py").read_text(encoding="utf-8")
    assert "bake_uv.write(obj, axf_mat, UV_NAME, tile_m)" in std     # baked maps place via bake_uv
    bake = (CORE / "bake_uv.py").read_text(encoding="utf-8")
    assert "* scene_unit_scale()" in bake


def test_svbrdf_materials_are_placed_like_car_paints():
    """Interior SVBRDFs (12 x 9 mm tiles) once had box projection only."""
    fm = (CORE / "flake_mapping.py").read_text(encoding="utf-8")
    assert "C.SVBRDF_NODE_IDNAME" in fm and '("UV",) if svbrdf' in fm
    assert "for node in axf_nodes(mat):" in fm
    rs = (CORE / "real_size_uv.py").read_text(encoding="utf-8")
    assert 'UV_NAME = "AxF Real Size"' in rs and "fm.set_mapping(mat, fm.MAPPING_UV, uv_name=UV_NAME)" in rs
