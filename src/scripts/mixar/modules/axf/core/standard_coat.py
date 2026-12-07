# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The clear coat normal map (orange peel) on the baked standard material.

A CarPaint2 file may carry a coat normal map over a tile of its own size
(coat_normal_mm). The AxF closure reads it bilinearly, wrapping, with x along the coat
coordinates' +U and y along +V, and scales its tilt by Orange Peel (1 = as measured,
0 = flat). The bake writes the same map, tilt already scaled and renormalised, as a
tangent-space normal map read through its own "AxF_Coat" UV map in coat tiles (placed
like the AxF material's maps, core/bake_uv.py) into Principled's Coat Normal, which
glTF exports as KHR_materials_clearcoat's clearcoatNormalTexture and USD/MaterialX as
the OpenPBR coat normal. Orange Peel 0, or a paint without the map: no map, flat coat.

Not carried: the closure also refracts light and view about the coat normal, so the
paint's own highlight wobbles with the orange peel; Principled's coat normal tilts only
the coat. Tilting the paint's normal by (n - 1) x the coat tilt was tried and measured
further from the AxF render (mean display difference 0.037 untilted, 0.041 tilted, on a
synthetic Orange Peel 3 map), so the paint keeps its own (flake) normal.

Pure numpy except load/wire (main thread)."""

from __future__ import annotations

import numpy as np

UV_NAME = "AxF_Coat"          # no space, as AxF_Flakes (MaterialX keeps the name as is)
KEY = "coat_normal"


def coat_normal_map(rows: np.ndarray, orange_peel: float) -> np.ndarray | None:
    """(H, W, 3) tangent-space normal map in 0..1 (row 0 = V = 0) from the node's coat
    image pixels (H, W, >=3, row 0 = Blender's bottom row, the kernel's row 0), with the
    tilt scaled by orange_peel; None when there is nothing to bake."""
    s = max(float(orange_peel), 0.0)
    if rows is None or s == 0.0:
        return None
    n = np.asarray(rows, np.float64)[..., :3].copy()
    n[..., :2] *= s
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)
    n[..., 2] = np.maximum(n[..., 2], 0.0)
    return (n * 0.5 + 0.5).astype(np.float32)


def wire(nt, principled, image) -> None:
    """Coat normal map -> Principled's Coat Normal through the "AxF_Coat" UV map."""
    x = principled.location.x - 700
    y = principled.location.y - 1200
    uvn = nt.nodes.new("ShaderNodeUVMap")
    uvn.uv_map = UV_NAME
    uvn.location = (x - 300, y)
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.label = "Coat: normal (orange peel)"
    tex.interpolation = 'Linear'       # the kernel reads it bilinearly too
    tex.location = (x, y)
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.uv_map = UV_NAME
    nm.location = (x + 300, y)
    nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], principled.inputs["Coat Normal"])
