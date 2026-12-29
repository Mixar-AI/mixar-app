# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bake an AxF SVBRDF (leather, plastics, fabrics) to a standard Principled material with
texture maps that glTF, FBX and USD carry (core/svbrdf_standard.py does the maths).

Main thread: read the node's atlas image (the scan's maps, already made tileable at
import when that option was on) and its artist controls. Worker thread: the per-texel
conversion and four 8-bit PNGs (base colour and specular tint sRGB, roughness and normal
as data). Main thread again: "<material> (Standard)" reads them through an "AxF_Maps" UV
map in scan tiles, placed as the AxF material places its maps (core/bake_uv.py), and goes
into the slots that held the AxF material (core/standard_bake.py: swap_material, partner).
"""

from __future__ import annotations

import json
import os
import threading

from .. import constants as C

UV_NAME = "AxF_Maps"          # no space (USD primvar / MaterialX naming, as AxF_Flakes)
SOCKETS = {"base": "Base Color", "specular_tint": "Specular Tint", "roughness": "Roughness"}


def svbrdf_node(mat):
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    return next((n for n in mat.node_tree.nodes if n.bl_idname == C.SVBRDF_NODE_IDNAME), None)


def _tile_m(mat) -> tuple:
    """The scan tile (width, height) in metres at the material's Map Scale."""
    from . import map_scale

    s = map_scale.get_scale(mat)
    for kind, tile in map_scale.tile_nodes(mat):
        if kind == map_scale.KIND_TEXTURE:
            w, h = map_scale.scan_tile_mm(tile)
            return (w * s / 1000.0, h * s / 1000.0)
    w, h = json.loads(mat.get("axf_model", "{}")).get("size_mm", (12.0, 9.0))
    return (float(w) * s / 1000.0, float(h) * s / 1000.0)


def gather(mat) -> dict:
    """Main thread: what the worker needs (no bpy objects)."""
    from . import bake_checks
    from .eevee_upgrade import table_pixels
    from .standard_bake import _value
    from .standard_flakes import bake_stem

    node = svbrdf_node(mat)
    if node is None or node.get(C.PROP_ATLAS) is None:
        raise ValueError("This material has no AxF SVBRDF data")
    return {
        "atlas": table_pixels(node[C.PROP_ATLAS]),         # (H + 1, 4W, 4), row 0 = V = 0
        "controls": {"diffuse_tint": _value(node, "Diffuse Tint", (1.0, 1.0, 1.0)),
                     "specular_tint": _value(node, "Specular Tint", (1.0, 1.0, 1.0)),
                     "roughness": _value(node, "Roughness", 1.0),
                     "normal_strength": _value(node, "Normal Strength", 1.0)},
        "tile_m": _tile_m(mat),
        "stem": bake_stem(mat),
        "not_carried": bake_checks.not_carried(mat, node, bake_checks.SVBRDF_CONTROLS,
                                               (C.NODE_IDNAME, C.SVBRDF_NODE_IDNAME)),
    }


def start(job: dict, on_done) -> threading.Thread:
    """Convert and write the maps on a worker thread; on_done(result or exception)."""
    def run():
        try:
            import tempfile

            from .standard_flakes import write_pngs
            from .svbrdf_standard import MAPS, SRGB, standard_maps

            maps = standard_maps(job["atlas"], **job["controls"])
            folder = tempfile.mkdtemp(prefix="mixar_axf_svbrdf_")
            result = {k: v for k, v in maps.items() if k not in MAPS}
            result["maps"] = write_pngs(maps, folder, job["stem"] + "_svbrdf", keys=MAPS, srgb=SRGB)
            result["mean_base"] = [float(c) for c in maps["base"].mean(axis=(0, 1))]
            result["tile_m"] = list(job["tile_m"])
            result["not_carried"] = job["not_carried"]
            result["kind"] = "svbrdf"
            on_done(result)
        except Exception as e:  # noqa: BLE001 - surfaced by the operator
            on_done(e)

    thread = threading.Thread(target=run, name="axf_svbrdf_bake", daemon=True)
    thread.start()
    return thread


def build_material(axf_mat, result: dict):
    """Create or update "<AxF material> (Standard)" from the converted maps."""
    import shutil

    import bpy

    from . import standard_flakes as sf
    from .standard_bake import PROP_STANDARD, PROP_STANDARD_FIT, PROP_STANDARD_OF, SUFFIX
    from .svbrdf_standard import SRGB

    name = axf_mat.get(PROP_STANDARD) or (axf_mat.name + SUFFIX)
    std = bpy.data.materials.get(name) or bpy.data.materials.new(axf_mat.name + SUFFIX)
    std.use_nodes = True
    nt = std.node_tree
    nt.nodes.clear()
    p = nt.nodes.new("ShaderNodeBsdfPrincipled")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (300, 0)
    nt.links.new(p.outputs[0], out.inputs["Surface"])
    p.inputs["Metallic"].default_value = 0.0
    p.inputs["IOR"].default_value = result["ior"]
    p.inputs["Specular IOR Level"].default_value = 0.5      # F0 = F0(IOR) x Specular Tint
    sf.remove_old_images(std.name)
    images = sf.load_images(result["maps"], std.name, srgb=SRGB)
    x, y = p.location.x - 700, p.location.y
    uvn = nt.nodes.new("ShaderNodeUVMap")
    uvn.uv_map = UV_NAME
    uvn.location = (x - 300, y)
    for i, (key, img) in enumerate(images.items()):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.label = f"AxF: {key}"
        tex.interpolation = 'Linear'      # filtered and mipmapped at a distance, as engines read it
        tex.location = (x, y - i * 280)
        nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
        if key in SOCKETS:
            nt.links.new(tex.outputs["Color"], p.inputs[SOCKETS[key]])
        else:
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.uv_map = UV_NAME
            nm.location = (x + 300, y - i * 280)
            nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], p.inputs["Normal"])
    shutil.rmtree(os.path.dirname(next(iter(result["maps"].values()))), ignore_errors=True)
    std.diffuse_color = (*result["mean_base"], 1.0)        # viewport solid colour
    std[PROP_STANDARD_OF] = axf_mat.name
    std[PROP_STANDARD_FIT] = json.dumps({k: result[k] for k in (
        "kind", "ior", "f0_ref", "model", "fresnel", "spec_clipped", "base_clipped",
        "anisotropic_share", "tile_m", "not_carried")})
    axf_mat[PROP_STANDARD] = std.name
    return std


def add_bake_uvs(objects, result: dict, axf_mat) -> dict:
    from . import bake_uv

    return bake_uv.write_all(objects, axf_mat, {UV_NAME: tuple(result["tile_m"])})
