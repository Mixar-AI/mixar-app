# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Export Texture Set for Unreal: a baked standard material's values as Unreal maps plus a
guide (README.txt) and a manifest (unreal_texture_set.json) saying where each map goes.

gather() runs on the main thread and only copies: the Principled inputs' constants and
each linked image's packed PNG bytes (or file path), its colour space and UV map, and the
UV map order on every mesh using the material. export() runs on a worker thread: decodes,
converts (core/unreal_maps.py) and writes. Nothing touches the scene."""

from __future__ import annotations

import json
import os
import re

import numpy as np

from .unreal_maps import FLAT, unreal_maps

SOCKETS = {"base": "Base Color", "metallic": "Metallic", "roughness": "Roughness",
           "specular_tint": "Specular Tint", "normal": "Normal", "coat_normal": "Coat Normal"}
CONSTANTS = {"ior": "IOR", "specular_level": "Specular IOR Level", "coat_weight": "Coat Weight",
             "coat_roughness": "Coat Roughness", "coat_ior": "Coat IOR"}
MANIFEST = "unreal_texture_set.json"
GUIDE = "README.txt"

# The Texture Sample's Sampler Type each compression needs (Unreal refuses to compile a
# Masks texture sampled as Linear Color).
SAMPLER = {"Default": "Color", "Masks": "Masks", "Normalmap": "Normal"}
# name: (Unreal pin, sRGB, compression, which sources set its UV map)
PINS = {
    "BaseColor": ("Base Color", True, "Default", ("base",)),
    "ORM": ("R: Ambient Occlusion, G: Roughness, B: Metallic", False, "Masks", ("roughness", "metallic")),
    "Specular": ("Specular", False, "Masks", ("specular_tint",)),
    "ClearCoat": ("R: Clear Coat, G: Clear Coat Roughness", False, "Masks", ()),
    "BottomNormal": ("Clear Coat Bottom Normal (ClearCoatNormalCustomOutput node)", False, "Normalmap", ("normal",)),
}


def safe_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    return s or "Material"


def _principled(mat):
    nodes = mat.node_tree.nodes if mat and mat.node_tree else []
    return next((n for n in nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)


def _image_source(socket) -> dict | None:
    """The image behind a linked input (through a Normal Map node): its bytes or path,
    colour space and UV map. None when the input is not an image texture."""
    node = socket.links[0].from_node
    uv = None
    if node.bl_idname == "ShaderNodeNormalMap":
        uv = node.uv_map or None
        col = node.inputs["Color"]
        if not col.is_linked:
            return None
        node = col.links[0].from_node
    if node.bl_idname != "ShaderNodeTexImage" or node.image is None:
        return None
    vec = node.inputs["Vector"]
    if vec.is_linked and vec.links[0].from_node.bl_idname == "ShaderNodeUVMap":
        uv = vec.links[0].from_node.uv_map or uv
    img = node.image
    import bpy

    return {"bytes": bytes(img.packed_file.data) if img.packed_file else None,
            "path": bpy.path.abspath(img.filepath) if not img.packed_file else None,
            "srgb": img.colorspace_settings.name == "sRGB", "uv": uv, "name": img.name}


def gather(std_mat) -> dict:
    """Main thread: everything export() needs from a baked standard material."""
    import bpy

    from .standard_bake import PROP_STANDARD_FIT

    p = _principled(std_mat)
    if p is None:
        raise ValueError("no Principled BSDF in the material")
    try:
        fit = json.loads(std_mat.get(PROP_STANDARD_FIT, "{}"))
    except (TypeError, ValueError):
        fit = {}
    src, images = {}, {}
    for key, sock in SOCKETS.items():
        inp = p.inputs[sock]
        if inp.is_linked:
            found = _image_source(inp)
            if found is None:
                raise ValueError(f"{sock} is driven by something other than an image texture")
            images[key] = found
        elif key not in ("normal", "coat_normal"):
            dv = inp.default_value
            src[key] = tuple(dv)[:3] if hasattr(dv, "__len__") else float(dv)
    for key, sock in CONSTANTS.items():
        src[key] = float(p.inputs[sock].default_value)
    meshes = {o.name: [u.name for u in o.data.uv_layers] for o in bpy.data.objects
              if o.type == 'MESH' and any(s.material is std_mat for s in o.material_slots)}
    kind = fit.get("kind") or ("car_paint" if src.get("coat_weight", 0.0) > 0 or "coat_normal" in images else "svbrdf")
    return {"name": std_mat.name, "kind": kind, "src": src, "images": images, "meshes": meshes}


def _srgb_to_linear(x):
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def decode(entry: dict) -> np.ndarray:
    """Worker thread: an image's pixels as linear floats, row 0 = V = 0 (normal maps stay
    0..1 encoded: they are data)."""
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(entry["bytes"]) if entry.get("bytes") else entry["path"])
    if im.mode not in ("L", "RGB", "RGBA", "I;16", "F"):
        im = im.convert("RGBA")
    a = np.asarray(im, np.float64)
    a = a / (65535.0 if im.mode == "I;16" else 1.0 if im.mode == "F" else 255.0)
    if a.ndim == 3:
        a = a[..., :3]
    if entry.get("srgb"):
        a = _srgb_to_linear(a)
    return a[::-1].copy()


def compact(a: np.ndarray) -> np.ndarray:
    """A map with one value everywhere (within half an 8-bit step) as a 4 x 4 map."""
    flat = a.reshape(-1, a.shape[-1]) if a.ndim == 3 else a.reshape(-1, 1)
    if a.shape[0] == FLAT or float(np.ptp(flat, axis=0).max()) > 0.5 / 255:
        return a
    return np.broadcast_to(flat[0], (FLAT, FLAT, flat.shape[1])).copy()


def _uv_for(name: str, kind: str, images: dict):
    if name == "Normal":
        keys = ("coat_normal",) if kind == "car_paint" else ("normal",)
    else:
        keys = PINS[name][3]
    for k in keys:
        if k in images and images[k].get("uv"):
            return images[k]["uv"]
    return None


def export(job: dict, folder: str) -> dict:
    """Worker thread: write the texture set into folder/<material>; returns the manifest."""
    from .standard_flakes import write_pngs

    src = dict(job["src"])
    for key, entry in job["images"].items():
        src[key] = decode(entry)
    kind = job["kind"]
    res = unreal_maps(src, kind)
    maps = {k: compact(v) for k, v in res["maps"].items()}
    stem = "T_" + safe_name(job["name"])
    out_dir = os.path.join(folder, safe_name(job["name"]))
    os.makedirs(out_dir, exist_ok=True)
    paths = write_pngs(maps, out_dir, stem, keys=tuple(maps), srgb=("BaseColor",))
    entries = []
    for name, path in paths.items():
        flat = maps[name].shape[0] == FLAT
        uv = None if flat else _uv_for(name, kind, job["images"])
        if name == "Normal":
            pin = ("Normal (the clear coat's normal: orange peel)" if kind == "car_paint" else "Normal")
            srgb, comp = False, "Normalmap"
        else:
            pin, srgb, comp, _ = PINS[name]
        entries.append({"file": os.path.basename(path), "map": name, "pin": pin, "srgb": srgb,
                        "compression": comp, "sampler": SAMPLER[comp], "uv_map": uv, "constant": flat,
                        "uv_channel": {m: uvs.index(uv) for m, uvs in job["meshes"].items() if uv in uvs}})
    manifest = {"material": job["name"], "kind": kind,
                "shading_model": "Clear Coat" if kind == "car_paint" else "Default Lit",
                "maps": entries, "stats": res["stats"], "meshes": job["meshes"], "folder": out_dir}
    with open(os.path.join(out_dir, MANIFEST), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    from .unreal_guide import guide_text

    with open(os.path.join(out_dir, GUIDE), "w", encoding="utf-8") as fh:
        fh.write(guide_text(manifest))
    return manifest
