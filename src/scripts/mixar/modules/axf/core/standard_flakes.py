# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Flake maps on the baked standard material (core/flake_maps.py makes the pixels).

Worker thread (no bpy): write the four maps over one flake tile as 8-bit PNGs (base
colour sRGB-encoded, as glTF and most engines expect; metallic, roughness and the
tangent-space normal as data). Main thread: load and pack them, wire them into the
Principled BSDF through the "AxF_Flakes" UV map, and give each mesh that UV map: a
world-space box projection divided by the flake tile size, so the tile repeats at the
paint's real scale in any app that reads a second UV channel (glTF TEXCOORD_1, FBX
UV sets, USD primvars). The clear coat keeps its own flat normal.
"""

from __future__ import annotations

import os

import numpy as np

# No space: USD writes the UV set as a primvar with spaces replaced, but Blender's
# MaterialX export keeps the name as is, so a space left MaterialX textures without UVs.
UV_NAME = "AxF_Flakes"
PROP_BAKED_IMAGE = "axf_standard_map"   # on images made by a bake, so a re-bake replaces them
MAPS = ("base", "metallic", "roughness", "normal")


def _srgb(x):
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def write_pngs(maps: dict, folder: str, stem: str) -> dict:
    """Worker thread: {map: path} of 8-bit PNGs (rows flipped to image order)."""
    import OpenImageIO as oiio

    out = {}
    for key in MAPS:
        a = np.asarray(maps[key], np.float64)
        if key == "base":
            a = _srgb(a)
        if a.ndim == 2:
            a = a[..., None]
        px = (np.clip(a, 0, 1)[::-1] * 255.0 + 0.5).astype(np.uint8)
        path = os.path.join(folder, f"{stem}_{key}.png")
        spec = oiio.ImageSpec(px.shape[1], px.shape[0], px.shape[2], oiio.UINT8)
        img = oiio.ImageOutput.create(path)
        if img is None or not img.open(path, spec) or not img.write_image(px):
            raise OSError(f"cannot write {path}")
        img.close()
        out[key] = path
    return out


def load_images(paths: dict, name: str) -> dict:
    """Main thread: load, pack and tag the maps; colour spaces as glTF reads them."""
    import bpy

    images = {}
    for key, path in paths.items():
        img = bpy.data.images.load(path, check_existing=False)
        img.name = f"{name} {key}"
        img.colorspace_settings.name = "sRGB" if key == "base" else "Non-Color"
        img.pack()
        img[PROP_BAKED_IMAGE] = name
        images[key] = img
    return images


def remove_old_images(name: str) -> None:
    import bpy

    for img in [i for i in bpy.data.images if i.get(PROP_BAKED_IMAGE) == name]:
        bpy.data.images.remove(img)


def add_flake_uv(obj, tile_m: float) -> bool:
    """Give obj's mesh the "AxF_Flakes" UV map: per face, world-space position on the
    face's dominant axis, in flake tiles. False when obj has no faces."""
    mesh = obj.data
    if obj.type != 'MESH' or not mesh.polygons:
        return False
    nv, nl, nf = len(mesh.vertices), len(mesh.loops), len(mesh.polygons)
    co = np.empty(nv * 3, np.float64)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(nv, 3)
    mw = np.array(obj.matrix_world, np.float64)
    world = co @ mw[:3, :3].T + mw[:3, 3]
    fn = np.empty(nf * 3, np.float64)
    mesh.polygons.foreach_get("normal", fn)
    fn = fn.reshape(nf, 3) @ np.linalg.inv(mw[:3, :3])        # normals to world (inverse transpose)
    start = np.empty(nf, np.int64)
    total = np.empty(nf, np.int64)
    mesh.polygons.foreach_get("loop_start", start)
    mesh.polygons.foreach_get("loop_total", total)
    vidx = np.empty(nl, np.int64)
    mesh.loops.foreach_get("vertex_index", vidx)
    # Faces own contiguous loop ranges; ordered by loop_start they cover 0..nl-1.
    order = np.argsort(start, kind="stable")
    face_of_loop = np.repeat(order, total[order])
    p = world[vidx]
    n = fn[face_of_loop]
    ax = np.argmax(np.abs(n), axis=1)
    s = np.sign(n[np.arange(nl), ax])
    s[s == 0] = 1.0
    # z-dominant: (s x, y); x-dominant: (s y, z); y-dominant: (-s x, z) -> right-handed.
    u = np.where(ax == 2, s * p[:, 0], np.where(ax == 0, s * p[:, 1], -s * p[:, 0]))
    v = np.where(ax == 2, p[:, 1], p[:, 2])
    uv = np.stack([u, v], axis=1) / tile_m
    layer = mesh.uv_layers.get(UV_NAME) or mesh.uv_layers.new(name=UV_NAME, do_init=False)
    layer.data.foreach_set("uv", uv.astype(np.float32).ravel())
    mesh.update()
    return True


def wire(nt, principled, images: dict) -> None:
    """Connect the maps to the Principled BSDF through the "AxF_Flakes" UV map."""
    x = principled.location.x - 700
    y = principled.location.y
    uvn = nt.nodes.new("ShaderNodeUVMap")
    uvn.uv_map = UV_NAME
    uvn.location = (x - 300, y)
    sockets = {"base": "Base Color", "metallic": "Metallic", "roughness": "Roughness"}
    for i, key in enumerate(MAPS):
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = images[key]
        tex.label = f"Flakes: {key}"
        # Linear, not Closest: Closest also turns off filtering and mipmaps, so EEVEE and
        # game engines would pick one random flake texel per pixel at any normal viewing
        # distance (glitter noise, a broken highlight) instead of averaging them.
        tex.interpolation = 'Linear'
        tex.location = (x, y - i * 280)
        nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
        if key in sockets:
            nt.links.new(tex.outputs["Color"], principled.inputs[sockets[key]])
        else:
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.uv_map = UV_NAME
            nm.location = (x + 300, y - i * 280)
            nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], principled.inputs["Normal"])
