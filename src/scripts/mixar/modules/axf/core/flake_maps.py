# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Tiling flake maps for the baked standard material. Pure numpy.

A CarPaint2 flake BTF is a table of zero-mean sparkle images indexed by half-angle
bins: the paint's average lives in the colour table, and the flakes redistribute that
light into a dense grain over the highlight (a minority of texels glow, most are a
little darker). Neighbouring bins hold independent random images, so no single flake
can be followed across angles; a standard material can match the grain's statistics.

Import keeps a small grain source on the node (grain_source): the strongest bin's
image divided by the plain highlight's luminance there, so 1 means "as bright again as
the plain paint", plus the bins' sparkle energy. Bake to Standard Material turns it
into maps over one flake tile (the file's patch size, e.g. 25.6 mm), read through a
dedicated UV map (maps_from_grain):
- base colour: the fitted colour scaled by 1 + grain x source, renormalised to the
  fitted mean (zero-mean grain, no black texels);
- the brightest `twinkle` share of texels: the measured flake hue, at least half
  metallic, roughness `flake_roughness`, and tilted (normal map) by angles drawn from
  the bins' sparkle energy x their solid angle, so the glints move with the view.

Defaults (grain 1, twinkle 0.02, flake roughness 0.3) were chosen against close-up
Cycles renders of the AxF material in the vendor's preview scene on silver, red, white
and blue (sparkle contrast and glint share per ring of light angle).
"""

from __future__ import annotations

import math

import numpy as np

from . import model_eval
from .payload import flake_rgb_matrix, spectral_to_rec709_matrix

LUM = np.array([0.2126, 0.7152, 0.0722])
TILE = 1024
GRAIN = 1.0
TWINKLE = 0.02
FLAKE_ROUGHNESS = 0.3


def _plain_highlight_y(m: dict, theta_h_deg: float) -> float:
    """Luminance of the paint without flakes where the refracted half-angle is theta_h
    and light = view (theta_d = 0)."""
    prep = dict(model_eval.prepare(m), flake_means=None)
    n = m["ior"] if m["refractive"] else 1.0
    th = math.asin(min(n * math.sin(math.radians(theta_h_deg)), 0.999))
    w = np.array([math.sin(th), 0.0, math.cos(th)])
    v = model_eval.eval_cos(m, prep, w, w)
    if m["table_space"] == "spectral":
        v = v @ spectral_to_rec709_matrix(m["wavelengths"])
    return float(v @ LUM)


def flake_statistics(m: dict) -> dict:
    """Per half-angle bin (theta_d = 0 row): positive sparkle energy and the plain
    highlight's luminance there."""
    lut, F = m["lut"], m["flakes"]
    M = flake_rgb_matrix(m)
    nb = 90.0 / m["num_theta_f"]
    bins = []
    for c in range(lut.shape[1]):
        i = int(lut[0, c])
        if i < 0:
            continue
        y = (F[i] @ M.T) @ LUM
        bins.append({"theta_h": (c + 0.5) * nb, "patch": i,
                     "energy": float(np.clip(y, 0, None).mean()),
                     "plain_y": _plain_highlight_y(m, (c + 0.5) * nb)})
    return {"bin_deg": nb, "bins": bins, "ior": float(m["ior"]), "refractive": bool(m["refractive"])}


def _resample_axis(a: np.ndarray, size: int, axis: int) -> np.ndarray:
    """Resample one axis to size: box-average when it shrinks by a whole factor, otherwise
    nearest texel (a smaller patch is repeated, never blurred, so its flakes stay crisp)."""
    n = a.shape[axis]
    if n == size:
        return a
    if n > size and n % size == 0:
        step = n // size
        shape = a.shape[:axis] + (size, step) + a.shape[axis + 1:]
        return a.reshape(shape).mean(axis=axis + 1)
    idx = np.minimum(((np.arange(size) + 0.5) * n / size).astype(np.int64), n - 1)
    return np.take(a, idx, axis=axis)


def _resample_patch(rgb: np.ndarray, size: int) -> np.ndarray:
    """A flake patch (rows, cols, 3) of any size, square or not, as size x size covering the
    same physical patch: the grain tile maps onto one patch (patch_mm), whatever its texels."""
    return _resample_axis(_resample_axis(rgb, size, 0), size, 1)


def grain_source(m: dict, size: int = TILE) -> dict | None:
    """What the bake needs from the flakes (None for a paint without them): the strongest
    bin's image in linear Rec.709 over its plain highlight, size x size, and the stats."""
    if m.get("flakes") is None or not np.asarray(m["lut"]).size:
        return None
    stats = flake_statistics(m)
    strongest = max(stats["bins"], key=lambda b: b["energy"])
    rgb = _resample_patch(m["flakes"][strongest["patch"]] @ flake_rgb_matrix(m).T, size)
    rel = rgb / max(strongest["plain_y"], 1e-9)
    return {"rel": rel.astype(np.float32), "stats": stats}


def _bin_weights(stats: dict) -> np.ndarray:
    """Share of glints per half-angle bin: sparkle energy x the bin's solid angle."""
    nb = math.radians(stats["bin_deg"])
    w = np.array([b["energy"] * 2 * math.pi * math.sin(math.radians(b["theta_h"])) * nb
                  for b in stats["bins"]])
    return w / max(w.sum(), 1e-12)


def maps_from_grain(source: dict, fit: dict, *, tint=(1.0, 1.0, 1.0), grain: float = GRAIN,
                    twinkle: float = TWINKLE, flake_roughness: float = FLAKE_ROUGHNESS,
                    seed: int = 7) -> dict:
    """Base colour (linear), metallic, roughness and tangent-space normal (0..1) maps
    over one flake tile, from a grain_source() and a standard_fit result. tint: the
    node's Tint, which the AxF closure applies to the flakes as well as the paint (the
    fitted base colour already carries it; the twinkles' measured hue does not)."""
    rng = np.random.default_rng(seed)
    rel_rgb = np.asarray(source["rel"], np.float64)
    stats = source["stats"]
    rel = rel_rgb @ LUM
    size = rel.shape[0]
    scale = np.clip(1.0 + grain * rel, 0.05, None)
    scale /= scale.mean()                                             # keep the fitted average
    base = np.asarray(fit["base_color"], np.float64)
    base_map = np.clip(base[None, None, :] * scale[..., None], 0, 1)
    bright = rel >= np.quantile(rel, 1.0 - twinkle)
    hue = np.clip(rel_rgb[bright].mean(axis=0) * np.clip(np.asarray(tint, np.float64), 0.0, None), 1e-6, None)
    hue = hue / hue.max()
    lum_b = base_map[bright] @ LUM
    base_map[bright] = np.clip(hue[None, :] * (lum_b / max(float(hue @ LUM), 1e-6))[:, None], 0, 1)
    met_map = np.full((size, size), float(fit["metallic"]))
    met_map[bright] = max(float(fit["metallic"]), 0.5)
    rough_map = np.full((size, size), float(fit["roughness"]))
    rough_map[bright] = flake_roughness
    centres = np.array([b["theta_h"] for b in stats["bins"]])
    k = int(bright.sum())
    t_r = rng.choice(centres, size=k, p=_bin_weights(stats)) + rng.uniform(-0.5, 0.5, k) * stats["bin_deg"]
    n = stats["ior"] if stats["refractive"] else 1.0
    # Principled's base is not refracted: a flake seen at refracted half-angle t_r
    # glints outside where sin(t_o) = n sin(t_r).
    t_o = np.arcsin(np.clip(n * np.sin(np.radians(np.abs(t_r))), 0, 0.999))
    phi = rng.uniform(0, 2 * math.pi, k)
    normal = np.zeros((size, size, 3))
    normal[..., 2] = 1.0
    normal[bright] = np.stack([np.sin(t_o) * np.cos(phi), np.sin(t_o) * np.sin(phi), np.cos(t_o)], -1)
    return {"base": base_map.astype(np.float32), "metallic": met_map.astype(np.float32),
            "roughness": rough_map.astype(np.float32), "normal": (normal * 0.5 + 0.5).astype(np.float32),
            "hue": hue.tolist(), "twinkle_share": float(bright.mean())}
