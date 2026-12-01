# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bake an AxF car paint to a standard Principled material that other apps can read.

Main thread: read the node's table image (a few hundred kilobytes: the colour table in
linear Rec.709 plus kd, IOR and lobes) and the node's artist controls. Worker thread:
standard_fit.fit_standard (a few seconds, numpy only). Main thread again: build or
update "<material> (Standard)" and put it in the slots that held the AxF material on the
chosen meshes. The AxF material gets a fake user so it survives the swap, and
swap_material() switches the slots back and forth.

The flakes enter the fit only through the colour table (their sparkle is not in the
table image); their effect on a scan's averaged colour is at most 0.35 dE00.
"""

from __future__ import annotations

import json
import os
import threading

from mixar.config.logging_config import get_logger

from .. import constants as C

logger = get_logger(__name__)

PROP_STANDARD = "axf_standard_material"   # on the AxF material: its standard material's name
PROP_STANDARD_OF = "axf_standard_of"      # on the standard material: the AxF material's name
PROP_STANDARD_FIT = "axf_standard_fit"    # on the standard material: the fit report (JSON)
SUFFIX = " (Standard)"


def car_paint_node(mat):
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    return next((n for n in mat.node_tree.nodes if n.bl_idname == C.NODE_IDNAME), None)


def _value(node, name, default):
    sock = node.inputs.get(name)
    if sock is None or sock.is_linked:
        return default
    v = sock.default_value
    return tuple(float(v[i]) for i in range(3)) if isinstance(default, tuple) else float(v)


def gather(mat) -> dict:
    """Main thread: what the worker needs (no bpy objects)."""
    from .eevee_upgrade import model_from_table_pixels, table_pixels

    node = car_paint_node(mat)
    if node is None or node.get(C.PROP_TABLE) is None:
        raise ValueError("This material has no AxF car paint data")
    job = {
        "model": model_from_table_pixels(table_pixels(node[C.PROP_TABLE])),
        "tint": _value(node, "Tint", (1.0, 1.0, 1.0)),
        "coat_reflection": _value(node, "Coat Reflection", 1.0),
        "coat_roughness": _value(node, "Coat Roughness", 0.0),
        "flake_strength": _value(node, "Flake Strength", 1.0),
        "grain": None,
        "name": mat.name + SUFFIX,
    }
    grain_img, stats = node.get(C.PROP_FLAKE_GRAIN), node.get(C.PROP_FLAKE_STATS)
    if grain_img is not None and stats:
        px = table_pixels(grain_img)                       # (H, W, 4), row 0 = bottom
        job["grain"] = {"rel": px[..., :3].copy(), "stats": json.loads(stats)}
        try:
            job["tile_m"] = float(json.loads(mat.get("axf_model", "{}"))["patch_mm"][0]) / 1000.0
        except (KeyError, IndexError, TypeError, ValueError):
            job["tile_m"] = 0.0256
        from .map_scale import bake_tile_m

        job["tile_m"] = bake_tile_m(mat, job["tile_m"])     # the artist's Map Scale
    return job


def start(job: dict, on_done, *, flakes: bool = True) -> threading.Thread:
    """Fit (and with flakes, make and write the flake maps) on a worker thread;
    on_done(result or exception) runs on that thread."""
    from .standard_fit import fit_standard

    def run():
        try:
            fit = fit_standard(job["model"], tint=job["tint"])
            fit["coat_weight"] = job["coat_reflection"]
            fit["coat_roughness"] = job["coat_roughness"]
            fit["flake_maps"] = None
            if flakes and job["grain"] is not None and job["flake_strength"] > 0:
                import tempfile

                from .flake_maps import maps_from_grain
                from .standard_flakes import write_pngs

                source = {"rel": job["grain"]["rel"] * job["flake_strength"],
                          "stats": job["grain"]["stats"]}
                maps = maps_from_grain(source, fit)
                folder = tempfile.mkdtemp(prefix="mixar_axf_std_")
                fit["flake_maps"] = write_pngs(maps, folder, "flakes")
                fit["tile_m"] = job["tile_m"]
            on_done(fit)
        except Exception as e:  # noqa: BLE001 - surfaced by the operator
            on_done(e)

    thread = threading.Thread(target=run, name="axf_standard_fit", daemon=True)
    thread.start()
    return thread


def build_material(axf_mat, fit: dict):
    """Create or update "<AxF material> (Standard)" from a fit (and its flake maps)."""
    import bpy

    from . import standard_flakes as sf

    name = axf_mat.get(PROP_STANDARD) or (axf_mat.name + SUFFIX)
    std = bpy.data.materials.get(name)
    if std is None:
        std = bpy.data.materials.new(axf_mat.name + SUFFIX)
    std.use_nodes = True
    nt = std.node_tree
    nt.nodes.clear()
    p = nt.nodes.new("ShaderNodeBsdfPrincipled")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (300, 0)
    nt.links.new(p.outputs[0], out.inputs["Surface"])
    p.inputs["Base Color"].default_value = (*fit["base_color"], 1.0)
    p.inputs["Metallic"].default_value = fit["metallic"]
    p.inputs["Roughness"].default_value = fit["roughness"]
    p.inputs["IOR"].default_value = 1.5
    p.inputs["Coat Weight"].default_value = fit["coat_weight"]
    p.inputs["Coat Roughness"].default_value = fit["coat_roughness"]
    p.inputs["Coat IOR"].default_value = fit["coat_ior"]
    sf.remove_old_images(std.name)
    if fit.get("flake_maps"):
        images = sf.load_images(fit["flake_maps"], std.name)
        sf.wire(nt, p, images)
        import shutil

        shutil.rmtree(os.path.dirname(next(iter(fit["flake_maps"].values()))), ignore_errors=True)
    std.diffuse_color = (*fit["base_color"], 1.0)
    std.metallic = fit["metallic"]
    std.roughness = fit["roughness"]
    std[PROP_STANDARD_OF] = axf_mat.name
    std[PROP_STANDARD_FIT] = json.dumps({**{k: fit[k] for k in (
        "base_color", "metallic", "roughness", "coat_weight", "coat_roughness", "coat_ior",
        "de_median", "de_p90")}, "flakes": bool(fit.get("flake_maps")),
        "tile_m": fit.get("tile_m", 0.0)})
    axf_mat[PROP_STANDARD] = std.name
    return std


def add_flake_uvs(objects, fit: dict) -> int:
    """Give every mesh in objects the "AxF_Flakes" UV map when the fit has flake maps."""
    from .standard_flakes import add_flake_uv

    if not fit.get("flake_maps"):
        return 0
    seen, done = set(), 0
    for obj in objects:
        if obj.type == 'MESH' and obj.data.as_pointer() not in seen:
            seen.add(obj.data.as_pointer())
            done += bool(add_flake_uv(obj, fit["tile_m"]))
    return done


def swap_material(objects, old, new) -> int:
    """Put new in every slot of objects that holds old. Returns the slots changed."""
    changed = 0
    for obj in objects:
        if obj.type != 'MESH':
            continue
        for slot in obj.material_slots:
            if slot.material is old:
                slot.material = new
                changed += 1
    # The material taken out keeps a fake user so a save cannot drop it.
    if changed:
        old.use_fake_user = True
    return changed


def partner(mat):
    """The other half of an AxF / standard pair, or None."""
    import bpy

    if mat is None:
        return None
    name = mat.get(PROP_STANDARD) or mat.get(PROP_STANDARD_OF)
    return bpy.data.materials.get(name) if name else None
