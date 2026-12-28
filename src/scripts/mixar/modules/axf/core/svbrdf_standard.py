# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""An AxF SVBRDF (leather, plastics, fabrics) as standard Principled BSDF maps. Pure numpy.

The AxF closure (intern/cycles/kernel/closure/bsdf_axf_svbrdf.h) is, per texel,
  f cos = (kd / pi + ks spec(l, v)) n.l   about the normal-map normal n,
spec = GGX D G1 G1 F / (4 n.l n.v) with Schlick F from the file's F0 (or F = 1), or a
normalised Ward lobe (no Fresnel). Principled (dielectric, metallic 0) is per texel
  diffuse (base / pi) under a GGX specular layer with dielectric Fresnel from F0',
so each texel maps in closed form:
- roughness = sqrt(alpha) (Principled's alpha is roughness squared); Ward's and the
  covariance variant's widths become one isotropic alpha (geometric mean; the scanned
  files are all isotropic GGX, so anisotropy is counted and reported, not baked);
- F0' = ks x F0 (GGX with Fresnel: equal at normal incidence; both rise toward grazing,
  Principled to 1 and the AxF lobe to ks), or ks without Fresnel (a normalised lobe
  reflects about ks);
- F0' per texel = Specular Tint x F0(IOR) at Specular IOR Level 0.5: one IOR per material,
  chosen so F0(IOR) covers the texels' F0' (99.9th percentile), and the tint map carries
  the rest in 0..1. glTF writes exactly this (KHR_materials_ior + KHR_materials_specular
  specularColorTexture);
- base colour = kd / (1 - E): Principled dims its diffuse by the specular layer's
  reflectance E, which the AxF Lambert term does not see. E is the GGX layer's albedo
  averaged over views (cosine weighted), single scattering, Schlick from F0', so linear in
  F0': E = F0' E1(r) + (1 - F0') Es(r), both tabulated over roughness once (spec_energy).
  The Schlick-average closed form F0' + (1 - F0') / 21 ignores roughness and lifted the
  blue seat leather (r 0.55) 4 % too bright in Cycles;
- normal map unchanged in its frame (x along +U, y along +V), the tilt scaled by Normal
  Strength; the node's Diffuse Tint, Specular Tint and Roughness enter as the kernel
  applies them.
Maps are at the scan's own texel size, read through a UV map in tile units."""

from __future__ import annotations

import math

import numpy as np

MODEL_WARD, MODEL_WARD_COV, MODEL_GGX = 0, 1, 2
F0_PERCENTILE = 99.9
F0_MAX = 0.95            # a texel brighter than a near-mirror is clipped (reported)
MAPS = ("base", "specular_tint", "roughness", "normal")
SRGB = ("base", "specular_tint")


def atlas_parts(px: np.ndarray) -> dict:
    """Split the node's atlas pixels ((H + 1, 4W, 4), row 0 = V = 0) into its maps."""
    px = np.asarray(px, np.float64)
    h, w = px.shape[0] - 1, px.shape[1] // 4
    if h <= 0 or w <= 0:
        raise ValueError("Not an AxF SVBRDF atlas")
    prm = px[h, 0]
    return {"kd": px[:h, :w, :3], "angle": px[:h, :w, 3], "ks": px[:h, w:2 * w, :3],
            "lobes": px[:h, 2 * w:3 * w, :3], "normal": px[:h, 3 * w:4 * w, :3],
            "model": int(round(prm[1])), "f0": float(prm[2]), "size": (w, h)}


def alpha_map(lobes: np.ndarray, model: int, rough: float) -> tuple[np.ndarray, np.ndarray]:
    """(isotropic alpha, anisotropy 0..1) per texel at the node's Roughness scale."""
    p0, p1, p2 = (lobes[..., i] * rough for i in range(3))
    if model == MODEL_GGX:
        return np.maximum(p0, 0.0), np.zeros_like(p0)
    if model == MODEL_WARD:
        ax, ay = np.abs(p0), np.abs(p1)
        hi, lo = np.maximum(ax, ay), np.minimum(ax, ay)
        return np.sqrt(ax * ay), 1.0 - lo / np.maximum(hi, 1e-12)
    # Covariance: S = [[a^2, b], [b, c^2]] (b already scaled by rough^2 in the kernel)
    sxx, sxy, syy = p0 * p0, lobes[..., 1] * rough * rough, p2 * p2
    det = np.maximum(sxx * syy - sxy * sxy, 0.0)
    tr = sxx + syy
    disc = np.sqrt(np.maximum(tr * tr / 4 - det, 0.0))
    l1, l2 = tr / 2 + disc, np.maximum(tr / 2 - disc, 0.0)
    return det ** 0.25, 1.0 - np.sqrt(l2 / np.maximum(l1, 1e-24))


def ior_from_f0(f0: float) -> float:
    r = math.sqrt(min(max(f0, 1e-6), F0_MAX))
    return (1 + r) / (1 - r)


def f0_from_ior(ior: float) -> float:
    return ((ior - 1) / (ior + 1)) ** 2


_ENERGY = {}


def spec_energy(r: np.ndarray, f0: np.ndarray) -> np.ndarray:
    """Cosine-weighted mean over views of the albedo of Principled's single-scattering GGX
    dielectric layer (Schlick F0), per texel, from a 33-step roughness table. Integrated
    over half vectors drawn by the GGX distribution itself (stratified, deterministic), so
    a near-mirror lobe is resolved as well as a rough one: E -> F0 + (1 - F0) / 21 at 0."""
    if not _ENERGY:
        n_u, n_phi, n_mu = 96, 48, 32
        u = (np.arange(n_u) + 0.5) / n_u
        phi = (np.arange(n_phi) + 0.5) / n_phi * 2 * math.pi
        mus = (np.arange(n_mu) + 0.5) / n_mu
        rs = np.linspace(0.0, 1.0, 33)
        e1, es = np.zeros(33), np.zeros(33)
        for i, rr in enumerate(rs):
            alpha = max(rr, 0.02) ** 2
            a2 = alpha * alpha
            th = np.arctan(alpha * np.sqrt(u / (1 - u)))[:, None]
            h = np.stack([np.sin(th) * np.cos(phi), np.sin(th) * np.sin(phi), np.cos(th) + 0 * phi], -1).reshape(-1, 3)

            def g1(c):
                return 2 * c / (c + np.sqrt(a2 + (1 - a2) * c * c))

            for mu in mus:
                v = np.array([math.sqrt(1 - mu * mu), 0.0, mu])
                vh = h @ v
                lz = 2 * vh * h[:, 2] - mu
                ok = (vh > 0) & (lz > 0)
                # pdf D(h) (n.h): the estimator of f (n.l) is G1(l) G1(v) (v.h) / ((n.v) (n.h)).
                wgt = np.where(ok, g1(np.clip(lz, 1e-6, 1)) * g1(mu) * vh / (mu * h[:, 2]), 0.0)
                s5 = (1 - np.clip(vh, 0, 1)) ** 5
                w = 2 * mu / n_mu                        # cosine weight over views
                e1[i] += w * float(wgt.mean())
                es[i] += w * float((wgt * s5).mean())
        _ENERGY.update(r=rs, e1=e1, es=es)
    r = np.clip(r, 0.0, 1.0)
    e1 = np.interp(r, _ENERGY["r"], _ENERGY["e1"])
    es = np.interp(r, _ENERGY["r"], _ENERGY["es"])
    return f0 * e1[..., None] + (1.0 - f0) * es[..., None]


def standard_maps(px: np.ndarray, *, diffuse_tint=(1, 1, 1), specular_tint=(1, 1, 1),
                  roughness: float = 1.0, normal_strength: float = 1.0) -> dict:
    """Principled maps (linear values; row 0 = V = 0) and the material constants."""
    a = atlas_parts(px)
    kd = np.clip(a["kd"] * np.clip(np.asarray(diffuse_tint, np.float64), 0, None), 0, None)
    ks = np.clip(a["ks"] * np.clip(np.asarray(specular_tint, np.float64), 0, None), 0, None)
    model, f0_file = a["model"], a["f0"]
    fresnel = model == MODEL_GGX and f0_file >= 0
    f0p = ks * f0_file if fresnel else ks
    peak = f0p.max(axis=-1)
    f0_ref = float(np.clip(np.percentile(peak, F0_PERCENTILE), 1e-4, F0_MAX))
    ior = ior_from_f0(f0_ref)
    f0_ref = f0_from_ior(ior)
    tint = f0p / f0_ref
    spec_clipped = float((tint.max(axis=-1) > 1.0 + 1e-6).mean())
    tint = np.clip(tint, 0.0, 1.0)
    f0_used = tint * f0_ref
    alpha, aniso = alpha_map(a["lobes"], model, max(float(roughness), 1e-4))
    rough = np.sqrt(np.clip(alpha, 0.0, 1.0))
    base = kd / np.maximum(1.0 - spec_energy(rough, f0_used), 1e-3)
    base_clipped = float((base.max(axis=-1) > 1.0 + 1e-6).mean())
    n = a["normal"].copy()
    n[..., :2] *= max(float(normal_strength), 0.0)
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)
    n[..., 2] = np.maximum(n[..., 2], 0.0)
    return {
        "base": np.clip(base, 0, 1).astype(np.float32),
        "specular_tint": tint.astype(np.float32),
        "roughness": rough.astype(np.float32),
        "normal": (n * 0.5 + 0.5).astype(np.float32),
        "ior": float(ior), "f0_ref": float(f0_ref), "model": model, "fresnel": bool(fresnel),
        "spec_clipped": spec_clipped, "base_clipped": base_clipped,
        "anisotropic_share": float((aniso > 0.1).mean()), "size": a["size"],
    }
