# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Fit a standard Principled BSDF (with a clear coat) to an AxF car paint. Pure numpy.

Other apps read only standard materials, so "Bake to Standard Material" replaces the
measured paint with the closest Principled BSDF: base colour, metallic, roughness, and
a clear coat with the file's IOR and roughness 0 (CarPaint2's coat is a smooth
dielectric, which Principled's coat at roughness 0 matches exactly).

The paint under the coat is sampled with the reference evaluator (model_eval) over a
grid of light and view directions; a single-scattering model of Cycles' Principled
BSDF is evaluated at the same directions and its five parameters are fitted to
minimise CIEDE2000. What a standard material cannot do is stated by the residual: it
cannot change colour with angle as the table does, and the flakes enter as their mean.

Principled model (Blender 4/5, metallic-roughness with coat), per direction pair:
  base = (1 - m) (b / pi (1 - F_d(nv)) + spec_d) + m spec_m
  spec = D_ggx G_smith F / (4 nl nv), alpha = roughness^2
  F_d: dielectric Fresnel, IOR 1.5; F_m: Schlick from F0 = b (F82 tint white)
  coat at roughness 0 and weight w attenuates what is under it by (1 - w F_coat(nv))

The AxF node's Coat Reflection scales only the coat's own mirror: the paint under it is
attenuated by the coat whatever its value. Principled's Coat Weight scales both, and
stops at 1. So the fit is run at the Coat Weight the baked material will use
(Coat Reflection, at most 1), and the base colour takes up the attenuation the weaker
coat no longer applies; above 1 the coat mirror cannot be brighter than Principled's
full coat, and the report says so (coat_reflection_clamped).
"""

from __future__ import annotations

import math

import numpy as np

from . import model_eval
from .approx_fit import _ct, _fresnel, _hemisphere, _refract, _table_lookup
from .payload import spectral_to_rec709_matrix, table_rgb709

BASE_IOR = 1.5
VIEW_DEG = np.arange(5.0, 80.0, 10.0)              # 8 view angles
LIGHT_DEG = np.arange(0.0, 85.0, 10.0)             # 9 light polar angles
LIGHT_AZ_DEG = np.arange(0.0, 360.0, 30.0)         # 12 light azimuths
REPORT_MAX_VIEW = 60.0                              # views reported as "typical"


PEAK_DEG = np.arange(1.25, 30.0, 2.5)              # half-angles sampled around the mirror
PEAK_AZ_DEG = np.arange(0.0, 360.0, 45.0)
PEAK_WEIGHT = 10.0                                  # log-brightness term on the highlight ring
ALBEDO_WEIGHT = 20.0                                # log-energy term per view


def _directions():
    """(lights, views): unit vectors, normal +z; view in the xz plane (isotropic model).
    A coarse hemisphere grid, plus a dense ring of lights around each view's mirror
    direction: a narrow highlight carries most of a metallic paint's light, and a 10
    degree grid alone misses its width and so its energy."""
    L, V, peak = [], [], []
    for tv in np.radians(VIEW_DEG):
        v = np.array([math.sin(tv), 0.0, math.cos(tv)])
        for tl in np.radians(LIGHT_DEG):
            for az in np.radians(LIGHT_AZ_DEG):
                if tl == 0 and az > 0:
                    continue
                L.append([math.sin(tl) * math.cos(az), math.sin(tl) * math.sin(az), math.cos(tl)])
                V.append(v)
                peak.append(False)
        # Lights whose half vector with v sits at angle th from the normal: l = reflect(v, h).
        for th in np.radians(PEAK_DEG):
            for az in np.radians(PEAK_AZ_DEG):
                h = np.array([math.sin(th) * math.cos(az), math.sin(th) * math.sin(az), math.cos(th)])
                l = 2.0 * float(h @ v) * h - v
                if l[2] > 0.02:
                    L.append(l / np.linalg.norm(l))
                    V.append(v)
                    peak.append(True)
    return np.asarray(L), np.asarray(V), np.asarray(peak)


def axf_albedo(m: dict, views_deg=VIEW_DEG) -> np.ndarray:
    """Light reflected by the paint under the coat for a uniform white sky, per view
    (linear Rec.709, flakes excluded): the energy a highlight too narrow to sample holds."""
    table = table_rgb709(m)
    wi, dw = _hemisphere(180, 360)
    ior = m["ior"] if m["refractive"] else 1.0
    wi_r = _refract(wi, 1.0 / ior) if m["refractive"] else wi
    t_i = 1 - _fresnel(wi[..., 2], m["ior"])
    out = []
    for tv in np.radians(views_deg):
        wo = np.array([math.sin(tv), 0.0, math.cos(tv)])
        wo_r = _refract(wo, 1.0 / ior) if m["refractive"] else wo
        t_o = 1 - _fresnel(wo[2], m["ior"])
        h = wi_r + wo_r
        h /= np.linalg.norm(h, axis=-1, keepdims=True)
        nh, nl, nv = h[..., 2], wi_r[..., 2], wo_r[2]
        vh = np.clip(np.sum(h * wo_r, -1), 1e-6, 1)
        T = _table_lookup(table, np.arccos(vh), np.arccos(np.clip(nh, 0, 1)), m.get("table_texel_offset", 0.0))
        f = T * (m["kd"] / math.pi + _ct(m, nh, nv, nl, vh))[..., None] * (t_i * t_o)[..., None]
        out.append(np.sum(f * (wi[..., 2] * dw)[..., None], axis=(0, 1)))
    return np.asarray(out)


def principled_albedo(base, metallic, views_deg, coat_ior, coat_weight=1.0):
    """Energy of principled_cos under a white sky, per view (Fresnel-weighted, the
    microfacet energy loss ignored): enough to tell a dark paint from a bright metal."""
    base = np.asarray(base, np.float64)
    mu = np.cos(np.radians(views_deg))
    f_d = _fresnel(mu, BASE_IOR)[:, None]
    f_m = base[None, :] + (1.0 - base[None, :]) * ((1.0 - mu) ** 5)[:, None]
    under = (1.0 - metallic) * (base[None, :] * (1.0 - f_d) + f_d) + metallic * f_m
    return under * (1.0 - coat_weight * _fresnel(mu, coat_ior))[:, None]


def sample_axf(m: dict) -> dict:
    """The paint under the coat (f * cos, linear Rec.709, flakes as their mean)."""
    prep = model_eval.prepare(m)
    L, V, peak = _directions()
    vals = np.array([model_eval.eval_cos(m, prep, l, v) for l, v in zip(L, V)])
    if m["table_space"] == "spectral":
        vals = vals @ spectral_to_rec709_matrix(m["wavelengths"])
    return {"L": L, "V": V, "rgb": vals, "peak": peak}


def principled_cos(L, V, base, metallic, roughness, coat_ior, coat_weight=1.0):
    """Single-scattering Principled BSDF under a roughness-0 coat of weight coat_weight:
    f * cos (no coat mirror). Cycles layers the base under the coat by 1 - w F(nv)."""
    base = np.asarray(base, np.float64)
    nl = np.clip(L[:, 2], 1e-6, 1.0)
    nv = np.clip(V[:, 2], 1e-6, 1.0)
    H = L + V
    H /= np.linalg.norm(H, axis=1, keepdims=True)
    nh = np.clip(H[:, 2], 0.0, 1.0)
    vh = np.clip(np.sum(V * H, axis=1), 0.0, 1.0)
    a2 = max(roughness, 0.02) ** 4
    D = a2 / (math.pi * (nh * nh * (a2 - 1.0) + 1.0) ** 2)

    def g1(c):
        return 2.0 * c / (c + np.sqrt(a2 + (1.0 - a2) * c * c))

    shared = D * g1(nl) * g1(nv) / (4.0 * nl * nv)
    f_d = _fresnel(vh, BASE_IOR)
    spec_d = (shared * f_d)[:, None]
    schlick = (1.0 - vh) ** 5
    f_m = base[None, :] + (1.0 - base[None, :]) * schlick[:, None]
    spec_m = shared[:, None] * f_m
    diffuse = base[None, :] / math.pi * (1.0 - _fresnel(nv, BASE_IOR))[:, None]
    under = (1.0 - metallic) * (diffuse + spec_d) + metallic * spec_m
    coat = (1.0 - coat_weight * _fresnel(nv, coat_ior))[:, None]
    return under * coat * nl[:, None]


def _lab(rgb, white_y):
    from .colorimetry import xyz_to_lab
    from .. import constants as C

    to_xyz = np.linalg.inv(np.asarray(C.XYZ_TO_REC709))
    white = np.array([0.95047, 1.0, 1.08883]) * white_y
    return xyz_to_lab(np.clip(rgb, 0.0, None) @ to_xyz.T, white)


def _nelder_mead(f, x0, step=0.5, iters=400):
    pts = [np.asarray(x0, float)] + [np.asarray(x0, float) + step * e for e in np.eye(len(x0))]
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = np.argsort(vals)
        pts = [pts[i] for i in order]
        vals = [vals[i] for i in order]
        if vals[-1] - vals[0] < 1e-9:
            break
        c = np.mean(pts[:-1], axis=0)
        xr = c + (c - pts[-1]); fr = f(xr)
        if fr < vals[0]:
            xe = c + 2 * (c - pts[-1]); fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = c + 0.5 * (pts[-1] - c); fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                pts = [pts[0]] + [pts[0] + 0.5 * (p - pts[0]) for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]
    i = int(np.argmin(vals))
    return pts[i], vals[i]


def _sig(x):
    return 1.0 / (1.0 + np.exp(-x))


def _logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def fit_standard(m: dict, tint=(1.0, 1.0, 1.0), coat_reflection: float = 1.0) -> dict:
    """Principled parameters closest to the AxF paint (with the node's Tint, which
    multiplies everything under the coat, and its Coat Reflection, which becomes the
    Coat Weight the fit is run at), and the remaining ΔE00."""
    from .colorimetry import ciede2000

    s = sample_axf(m)
    tint = np.clip(np.asarray(tint, np.float64), 0.0, None)
    L, V, ref = s["L"], s["V"], s["rgb"] * tint[None, :]
    coat_ior = float(m["ior"]) if m["ior"] > 1.0 else BASE_IOR
    coat_reflection = max(float(coat_reflection), 0.0)
    coat_weight = min(coat_reflection, 1.0)              # Principled's Coat Weight stops at 1
    lum = ref @ np.array([0.2126, 0.7152, 0.0722])
    # White from the even grid: the dense highlight ring would push it so high that every
    # other direction reads as near black and stops counting in the fit.
    white_y = float(np.percentile(lum[~s["peak"]], 99.5)) or 1.0
    ref_lab = _lab(ref, white_y)

    def unpack(x):
        return _sig(x[:3]), float(_sig(x[3])), float(0.02 + 0.98 * _sig(x[4]))

    grid, peak = ~s["peak"], s["peak"]
    ref_logy = np.log(np.clip(lum[peak], 0.0, None) + 1e-6 * white_y)
    lum3 = np.array([0.2126, 0.7152, 0.0722])
    ref_alb = np.log(np.clip((axf_albedo(m) * tint[None, :]) @ lum3, 1e-9, None))

    def loss(x):
        # Colour difference on the even grid; on the highlight ring the brightness ratio,
        # in log, since there the paint is far above white and Lab saturates.
        b, met, r = unpack(x)
        rgb = principled_cos(L, V, b, met, r, coat_ior, coat_weight)
        de = ciede2000(_lab(rgb[grid], white_y), ref_lab[grid])
        logy = np.log(np.clip(rgb[peak] @ lum3, 0.0, None) + 1e-6 * white_y)
        alb = np.log(np.clip(principled_albedo(b, met, VIEW_DEG, coat_ior, coat_weight) @ lum3, 1e-9, None))
        return float(np.mean(de * de) + PEAK_WEIGHT * np.mean((logy - ref_logy) ** 2)
                     + ALBEDO_WEIGHT * np.mean((alb - ref_alb) ** 2))

    # Start: the colour seen at normal incidence, half metallic, mid roughness.
    normal = ref[(V[:, 2] > math.cos(math.radians(6))) & (L[:, 2] > 0.99)]
    b0 = np.clip(normal.mean(axis=0) * math.pi if len(normal) else np.full(3, 0.3), 0.01, 0.99)
    best = None
    for met0, r0 in ((0.5, 0.4), (0.9, 0.6), (0.1, 0.3), (0.95, 0.25), (0.3, 0.7)):
        x, val = _nelder_mead(loss, np.concatenate([_logit(b0), [_logit(met0), _logit((r0 - 0.02) / 0.98)]]))
        if best is None or val < best[1]:
            best = (x, val)
    b, met, r = unpack(best[0])
    de = ciede2000(_lab(principled_cos(L, V, b, met, r, coat_ior, coat_weight), white_y), ref_lab)
    typical = (V[:, 2] >= math.cos(math.radians(REPORT_MAX_VIEW))) & ~s["peak"]
    return {
        "base_color": [float(c) for c in b],
        "metallic": met,
        "roughness": r,
        "coat_weight": coat_weight,
        "coat_reflection": coat_reflection,
        "coat_reflection_clamped": coat_reflection > 1.0,
        "coat_roughness": 0.0,
        "coat_ior": coat_ior,
        "de_median": float(np.median(de[typical])),
        "de_p90": float(np.percentile(de[typical], 90)),
        "de_max": float(de.max()),
        "samples": int(len(de)),
    }
