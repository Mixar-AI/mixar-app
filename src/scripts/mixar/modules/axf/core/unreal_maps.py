# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""A baked standard material as an Unreal texture set (pure numpy).

The baked Principled BSDF holds every value Unreal's standard material can take, but
Unreal's FBX and USD importers drop most of them (measured on UE 5.8: no clear coat, no
metallic from FBX, roughness as Phong shininess, no specular colour, no IOR). So the
values are written as maps in Unreal's own terms, for the artist to wire by hand:

- BaseColor (sRGB). Principled dims a dielectric's diffuse by its specular layer's
  albedo E; Unreal's Default Lit and Clear Coat models add diffuse and specular without
  that, so the colour is multiplied by the same factor (1 - E) to keep the diffuse light
  the same, per texel; metallic texels are left as they are.
- ORM: R ambient occlusion (white), G roughness, B metallic, Unreal's usual packing.
  Roughness is the same GGX roughness in both (alpha = roughness^2).
- Specular: Unreal's grey Specular, F0 = 0.08 x Specular. Principled's
  F0 = Specular Tint x F0(IOR) x 2 x Specular IOR Level, per texel; its luminance is kept,
  its colour cannot be (reported), and F0 above 0.08 is clipped (reported).
- Normal (DirectX: green flipped from Blender's OpenGL convention). For a car paint this
  is the clear coat's normal (Unreal's Normal pin is the coat in the Clear Coat model;
  flat without orange peel) and BottomNormal carries the flakes, wired to Clear Coat
  Bottom Normal.
- ClearCoat: R Clear Coat, G Clear Coat Roughness. Unreal's coat is fixed at IOR 1.5
  (F0 0.04); another coat IOR is folded into the weight by F0(n) / 0.04, at most 1.

A value constant over the surface is written as a 4 x 4 map (renders the same as a big one).
Maps are linear values, row 0 = V = 0, as write_pngs expects."""

from __future__ import annotations

import numpy as np

UE_SPECULAR_F0 = 0.08          # Unreal's Specular 1.0 (0.5 = 0.04)
UE_COAT_F0 = 0.04              # Unreal's clear coat, IOR 1.5
FLAT = 4                       # size of a constant map
LUMA = np.array([0.2126, 0.7152, 0.0722])


def f0_from_ior(ior: float) -> float:
    return ((ior - 1.0) / (ior + 1.0)) ** 2


def _is_map(x) -> bool:
    return isinstance(x, np.ndarray) and x.ndim >= 2 and x.shape[0] > 1


def _shape(*vals):
    shapes = {v.shape[:2] for v in vals if _is_map(v)}
    if len(shapes) > 1:
        raise ValueError(f"maps of different sizes {sorted(shapes)}")
    return shapes.pop() if shapes else (FLAT, FLAT)


def _grid(x, shape, ch):
    """x (constant, colour or map) as an (H, W, ch) float array."""
    a = np.asarray(x, np.float64)
    if _is_map(a):
        a = a if a.ndim == 3 else a[..., None]
        return a[..., :ch] if a.shape[2] >= ch else np.repeat(a[..., :1], ch, axis=2)
    a = np.atleast_1d(a).ravel()
    v = a[:ch] if a.size >= ch else np.repeat(a[:1], ch)
    return np.broadcast_to(v, shape + (ch,)).copy()


def directx_normal(n_encoded, shape=None) -> np.ndarray:
    """A 0..1 encoded OpenGL tangent-space normal map (or None: flat) in DirectX order."""
    if n_encoded is None:
        n = np.broadcast_to(np.array([0.5, 0.5, 1.0]), (shape or (FLAT, FLAT)) + (3,)).copy()
    else:
        n = _grid(n_encoded, _shape(n_encoded), 3)
    n[..., 1] = 1.0 - n[..., 1]
    return n


def unreal_maps(src: dict, kind: str) -> dict:
    """src: the baked Principled inputs, each a map (H, W[, C], linear, normals 0..1
    encoded) or a constant: base, metallic, roughness, specular_tint, normal,
    coat_normal (maps or None), ior, specular_level, coat_weight, coat_roughness, coat_ior.
    Returns {"maps": {name: array}, "stats": {...}}."""
    from .svbrdf_standard import spec_energy

    base_in, met_in, rough_in, tint_in = (src.get(k) for k in ("base", "metallic", "roughness", "specular_tint"))
    shape = _shape(base_in, met_in, rough_in, tint_in)
    base = _grid(base_in, shape, 3)
    met = _grid(met_in if met_in is not None else 0.0, shape, 1)[..., 0]
    rough = np.clip(_grid(rough_in if rough_in is not None else 0.5, shape, 1)[..., 0], 0.0, 1.0)
    tint = _grid(tint_in if tint_in is not None else 1.0, shape, 3)
    f0_ior = f0_from_ior(float(src.get("ior", 1.5)))
    f0 = np.clip(tint * f0_ior * 2.0 * float(src.get("specular_level", 0.5)), 0.0, 1.0)

    # Diffuse: undo Principled's specular dimming for the dielectric part.
    e = spec_energy(rough, f0)
    k = (1.0 - met[..., None]) * (1.0 - e) + met[..., None]
    base_ue = np.clip(base * k, 0.0, 1.0)

    f0_lum = f0 @ LUMA
    spec = f0_lum / UE_SPECULAR_F0
    spec_clipped = float((spec > 1.0 + 1e-6).mean())
    chroma = (f0.max(axis=-1) - f0.min(axis=-1)) / np.maximum(f0_lum, 1e-9)
    orm = np.stack([np.ones(shape), rough, np.clip(met, 0.0, 1.0)], axis=-1)

    maps = {"BaseColor": base_ue, "ORM": orm, "Specular": np.clip(spec, 0.0, 1.0)[..., None]}
    stats = {"specular_clipped": spec_clipped,
             # Colour the grey Specular cannot keep, weighted by reflection strength (dark
             # texels' relative colour is noise and invisible).
             "specular_colour": float((chroma * f0_lum).sum() / max(float(f0_lum.sum()), 1e-12)),
             "base_scale": float(np.mean(k))}
    if kind == "car_paint":
        coat_ior = float(src.get("coat_ior", 1.5))
        fold = f0_from_ior(coat_ior) / UE_COAT_F0
        weight = float(src.get("coat_weight", 1.0)) * fold
        coat = np.zeros((FLAT, FLAT, 3))
        coat[..., 0] = min(max(weight, 0.0), 1.0)
        coat[..., 1] = min(max(float(src.get("coat_roughness", 0.0)), 0.0), 1.0)
        maps["ClearCoat"] = coat
        maps["Normal"] = directx_normal(src.get("coat_normal"))
        maps["BottomNormal"] = directx_normal(src.get("normal"))
        stats.update(coat_ior=coat_ior, coat_fold=fold, coat_clipped=weight > 1.0 + 1e-6)
    else:
        maps["Normal"] = directx_normal(src.get("normal"))
    return {"maps": maps, "stats": stats}
