# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""UV maps for a baked standard material's textures, placed the way the AxF material
places its maps, so the baked maps land where the measured ones did.

A standard material has no AxF coordinate graph: each texture is read through a UV map
in units of its tile (one UV unit = one flake patch, one coat map, one SVBRDF tile), which
every exporter writes as a UV set (glTF TEXCOORD_n, FBX UV sets, USD primvars). The
coordinates in metres come from the AxF material's own placement:
- along UV maps ("AxF Real Size", metres per UV unit): the object's real-size UV map,
  times its scale now over the scale it was written at, as the AxF shader reads it;
- box projection (the default, and the fallback for a mesh without that UV map): the
  object-space position times the object's scale and the scene's Unit Scale, on the
  dominant object-space normal axis, the importer's "AxF Box Projection" exactly.
The metres are divided by the tile size at the material's Map Scale. Written at bake
time: rescale the object or change the placement, then bake again.
"""

from __future__ import annotations

import numpy as np


def tile_uvs(metres: np.ndarray, tile_m) -> np.ndarray:
    """Per-loop UVs in metres -> tile units of a (width, height) tile in metres."""
    w, h = (tile_m, tile_m) if np.isscalar(tile_m) else tile_m
    return np.asarray(metres, np.float64) / np.array([float(w), float(h)])


def _loops(mesh):
    nf, nl = len(mesh.polygons), len(mesh.loops)
    start = np.empty(nf, np.int64); mesh.polygons.foreach_get("loop_start", start)
    total = np.empty(nf, np.int64); mesh.polygons.foreach_get("loop_total", total)
    vidx = np.empty(nl, np.int64); mesh.loops.foreach_get("vertex_index", vidx)
    return np.repeat(np.arange(nf), total), vidx


def box_metres(obj) -> np.ndarray:
    """Per loop: the AxF box projection in metres (object space, object scale and Unit
    Scale applied), on each face's dominant object-space normal axis."""
    from .box_projection import scene_unit_scale
    from .real_size_uv import box_uvs_metres

    mesh = obj.data
    nv, nf = len(mesh.vertices), len(mesh.polygons)
    co = np.empty(nv * 3, np.float64); mesh.vertices.foreach_get("co", co)
    scale = np.abs(np.array(obj.matrix_world.to_scale(), np.float64)) * scene_unit_scale()
    fn = np.empty(nf * 3, np.float64); mesh.polygons.foreach_get("normal", fn)
    face_of_loop, vidx = _loops(mesh)
    return box_uvs_metres(co.reshape(nv, 3) * scale, fn.reshape(nf, 3), vidx, face_of_loop)


def placement_metres(obj, axf_mat) -> tuple[np.ndarray, str]:
    """Per-loop coordinates in metres as axf_mat places its maps on obj, and which
    placement gave them ("uv" or "box")."""
    from . import flake_mapping as fm
    from .real_size_uv import PROP_REF, UV_NAME

    mesh = obj.data
    if axf_mat is not None and axf_mat.get(fm.PROP_MAPPING) == fm.MAPPING_UV:
        layer = mesh.uv_layers.get(axf_mat.get(fm.PROP_UV_MAP) or UV_NAME)
        if layer is not None:
            uv = np.empty(len(mesh.loops) * 2, np.float64); layer.data.foreach_get("uv", uv)
            uv = uv.reshape(-1, 2)
            if fm.PROP_UV_METRES in axf_mat:            # placed before real-size UV maps
                return uv * float(axf_mat[fm.PROP_UV_METRES]), "uv"
            ref = float(obj.get(PROP_REF, 0.0) or 0.0)
            return uv * (fm.mean_scale(obj) / ref if ref > 0 else 1.0), "uv"
    return box_metres(obj), "box"


def write(obj, axf_mat, uv_name: str, tile_m) -> str:
    """Give obj's mesh the UV map uv_name in tile units. Returns the placement used
    ("uv" / "box"), or "" when obj has no faces."""
    mesh = obj.data
    if obj.type != 'MESH' or not mesh.polygons:
        return ""
    metres, source = placement_metres(obj, axf_mat)
    uv = tile_uvs(metres, tile_m)
    layer = mesh.uv_layers.get(uv_name) or mesh.uv_layers.new(name=uv_name, do_init=False)
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())
    mesh.update()
    return source


def write_all(objects, axf_mat, maps: dict) -> dict:
    """maps: {uv_name: tile_m}. Write each on every mesh in objects (each mesh data once).
    Returns {"meshes": n, "uv": n placed along UV maps, "box": n by box projection}."""
    seen, out = set(), {"meshes": 0, "uv": 0, "box": 0}
    for obj in objects:
        if obj.type != 'MESH' or obj.data.as_pointer() in seen:
            continue
        seen.add(obj.data.as_pointer())
        source = ""
        for uv_name, tile_m in maps.items():
            source = write(obj, axf_mat, uv_name, tile_m) or source
        if source:
            out["meshes"] += 1
            out[source] += 1
    return out
