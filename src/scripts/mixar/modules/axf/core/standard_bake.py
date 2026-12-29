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
table image); their effect on a scan's averaged colour is at most 0.35 dE00. The coat
normal map (orange peel) becomes Principled's Coat Normal (core/standard_coat.py). Maps
are placed as the AxF material places its own (core/bake_uv.py), and whatever the bake
cannot carry (a linked control, other shader nodes) is listed (core/bake_checks.py).
SVBRDF materials bake in core/svbrdf_bake.py.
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
    from .standard_flakes import bake_stem

    node = car_paint_node(mat)
    if node is None or node.get(C.PROP_TABLE) is None:
        raise ValueError("This material has no AxF car paint data")
    from . import bake_checks

    job = {
        "model": model_from_table_pixels(table_pixels(node[C.PROP_TABLE])),
        "tint": _value(node, "Tint", (1.0, 1.0, 1.0)),
        "coat_reflection": _value(node, "Coat Reflection", 1.0),
        "coat_roughness": _value(node, "Coat Roughness", 0.0),
        "flake_strength": _value(node, "Flake Strength", 1.0),
        "orange_peel": _value(node, "Orange Peel", 1.0),
        "grain": None,
        "coat": None,
        "stem": bake_stem(mat),
        "not_carried": bake_checks.not_carried(mat, node, bake_checks.CAR_PAINT_CONTROLS,
                                               (C.NODE_IDNAME, C.SVBRDF_NODE_IDNAME)),
    }
    coat_img = node.get(C.PROP_COAT_NORMAL)
    if coat_img is not None and job["orange_peel"] > 0:
        job["coat"] = {"rows": table_pixels(coat_img)[..., :3].copy(), "tile_m": _coat_tile_m(mat)}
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


def _coat_tile_m(mat) -> tuple:
    """The coat map's tile (width, height) in metres at the material's Map Scale."""
    from . import map_scale

    s = map_scale.get_scale(mat)
    for kind, tile in map_scale.tile_nodes(mat):
        if kind == map_scale.KIND_COAT:
            w, h = map_scale.scan_tile_mm(tile)
            return (w * s / 1000.0, h * s / 1000.0)
    try:
        w, h = json.loads(mat.get("axf_model", "{}"))["coat_normal_mm"]
        return (float(w) * s / 1000.0, float(h) * s / 1000.0)
    except (KeyError, TypeError, ValueError):
        return (0.0, 0.0)


def _write_maps(job: dict, fit: dict, flakes: bool) -> None:
    """Worker thread: the coat normal map and the flake maps as PNGs in temporary folders
    (paths into fit)."""
    import tempfile

    from . import standard_coat as sc
    from .flake_maps import maps_from_grain
    from .standard_flakes import write_pngs

    fit["flake_maps"] = fit["coat_map"] = None
    coat = job.get("coat")
    if coat is not None and min(coat["tile_m"]) > 0:
        nmap = sc.coat_normal_map(coat["rows"], job["orange_peel"])
        if nmap is not None:
            folder = tempfile.mkdtemp(prefix="mixar_axf_coat_")
            fit["coat_map"] = write_pngs({sc.KEY: nmap}, folder, job["stem"], keys=(sc.KEY,), srgb=())[sc.KEY]
            fit["coat_tile_m"] = list(coat["tile_m"])
    if flakes and job["grain"] is not None and job["flake_strength"] > 0:
        source = {"rel": job["grain"]["rel"] * job["flake_strength"], "stats": job["grain"]["stats"]}
        maps = maps_from_grain(source, fit, tint=job["tint"])       # Tint reaches the flakes too
        folder = tempfile.mkdtemp(prefix="mixar_axf_std_")
        fit["flake_maps"] = write_pngs(maps, folder, job["stem"] + "_flakes")
        fit["tile_m"] = job["tile_m"]


def start(job: dict, on_done, *, flakes: bool = True) -> threading.Thread:
    """Fit (and with flakes, make and write the flake maps) on a worker thread;
    on_done(result or exception) runs on that thread."""
    from .standard_fit import fit_standard

    def run():
        try:
            # Coat Reflection becomes the Coat Weight the fit runs at (at most 1).
            fit = fit_standard(job["model"], tint=job["tint"], coat_reflection=job["coat_reflection"])
            fit["coat_roughness"] = job["coat_roughness"]
            fit["not_carried"] = job.get("not_carried")
            _write_maps(job, fit, flakes)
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
    import shutil

    if fit.get("flake_maps"):
        images = sf.load_images(fit["flake_maps"], std.name)
        sf.wire(nt, p, images)
        shutil.rmtree(os.path.dirname(next(iter(fit["flake_maps"].values()))), ignore_errors=True)
    if fit.get("coat_map"):
        from . import standard_coat

        image = sf.load_images({standard_coat.KEY: fit["coat_map"]}, std.name, srgb=())[standard_coat.KEY]
        standard_coat.wire(nt, p, image)
        shutil.rmtree(os.path.dirname(fit["coat_map"]), ignore_errors=True)
    std.diffuse_color = (*fit["base_color"], 1.0)
    std.metallic = fit["metallic"]
    std.roughness = fit["roughness"]
    std[PROP_STANDARD_OF] = axf_mat.name
    std[PROP_STANDARD_FIT] = json.dumps({**{k: fit[k] for k in (
        "base_color", "metallic", "roughness", "coat_weight", "coat_roughness", "coat_ior",
        "de_median", "de_p90")}, "flakes": bool(fit.get("flake_maps")),
        "coat_reflection": fit.get("coat_reflection", 1.0),
        "coat_reflection_clamped": bool(fit.get("coat_reflection_clamped")),
        "coat_normal": bool(fit.get("coat_map")), "coat_tile_m": fit.get("coat_tile_m"),
        "not_carried": fit.get("not_carried"), "kind": "car_paint",
        "tile_m": fit.get("tile_m", 0.0)})
    axf_mat[PROP_STANDARD] = std.name
    return std


def add_bake_uvs(objects, fit: dict, axf_mat) -> dict:
    """Give every mesh in objects the UV maps the baked maps read ("AxF_Flakes", "AxF_Coat"),
    placed as axf_mat places its own maps (core/bake_uv.py)."""
    from . import bake_uv
    from .standard_coat import UV_NAME as COAT_UV
    from .standard_flakes import UV_NAME as FLAKE_UV

    maps = {}
    if fit.get("flake_maps"):
        maps[FLAKE_UV] = fit["tile_m"]
    if fit.get("coat_map"):
        maps[COAT_UV] = tuple(fit["coat_tile_m"])
    return bake_uv.write_all(objects, axf_mat, maps) if maps else {"meshes": 0, "uv": 0, "box": 0}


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
