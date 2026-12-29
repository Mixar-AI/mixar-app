# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Flake maps on the baked standard material (core/flake_maps.py makes the pixels).

Worker thread (no bpy): write the four maps over one flake tile as 8-bit PNGs (base
colour sRGB-encoded, as glTF and most engines expect; metallic, roughness and the
tangent-space normal as data). Main thread: load and pack them, wire them into the
Principled BSDF through the "AxF_Flakes" UV map, and give each mesh that UV map, placed
as the AxF material places its maps (core/bake_uv.py: real size along UV maps, or its box
projection) and divided by the flake tile size, so the tile repeats at the paint's real
scale in any app that reads a second UV channel (glTF TEXCOORD_n, FBX UV sets, USD
primvars). The clear coat has its own normal (core/standard_coat.py) or none.
"""

from __future__ import annotations

import hashlib
import os

import numpy as np

from .. import constants as C

# No space: USD writes the UV set as a primvar with spaces replaced, but Blender's
# MaterialX export keeps the name as is, so a space left MaterialX textures without UVs.
UV_NAME = "AxF_Flakes"
PROP_BAKED_IMAGE = "axf_standard_map"   # on images made by a bake, so a re-bake replaces them
MAPS = ("base", "metallic", "roughness", "normal")


def bake_stem(mat) -> str:
    """USD shares one textures folder. Keep names distinct even after sanitizing or truncating."""
    from .unreal_textures import safe_name

    identity = mat.name + "\0" + mat.get(C.PROP_SOURCE_SHA256, "")
    tag = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"{safe_name(mat.name)[:32]}_{tag}"


def _srgb(x):
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def write_pngs(maps: dict, folder: str, stem: str, keys=MAPS, srgb=("base",)) -> dict:
    """Worker thread: {map: path} of 8-bit PNGs (rows flipped to image order); the keys in
    srgb are colours, written sRGB-encoded as glTF expects, the rest as data."""
    import OpenImageIO as oiio

    out = {}
    for key in keys:
        a = np.asarray(maps[key], np.float64)
        if key in srgb:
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


def load_images(paths: dict, name: str, srgb=("base",)) -> dict:
    """Main thread: load, pack and tag the maps; colour spaces as glTF reads them."""
    import bpy

    images = {}
    for key, path in paths.items():
        img = bpy.data.images.load(path, check_existing=False)
        filename = os.path.basename(path)
        img.name = filename
        img.colorspace_settings.name = "sRGB" if key in srgb else "Non-Color"
        img.pack()
        # USD references the image path but writes the packed file's basename.
        # Keep both in sync without retaining the deleted temporary directory.
        img.filepath_raw = "//" + filename
        for packed in img.packed_files:
            packed.filepath = img.filepath_raw
        img[PROP_BAKED_IMAGE] = name
        images[key] = img
    return images


def remove_old_images(name: str) -> None:
    import bpy

    for img in [i for i in bpy.data.images if i.get(PROP_BAKED_IMAGE) == name]:
        bpy.data.images.remove(img)


def add_flake_uv(obj, tile_m: float, axf_mat=None) -> bool:
    """Give obj's mesh the "AxF_Flakes" UV map in flake tiles, placed as axf_mat places
    its maps (core/bake_uv.py). False when obj has no faces."""
    from . import bake_uv

    return bool(bake_uv.write(obj, axf_mat, UV_NAME, tile_m))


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
