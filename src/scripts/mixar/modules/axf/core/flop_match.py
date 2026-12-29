# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Match Flop Reading: an opt-in darkening of the paint toward the flop. Pure numpy.

On the Pantora 2026 metallics the model is 7-65 % brighter than the instrument at the
flop (r45as110, 33 degrees of refracted half-angle from the highlight) while it matches
within a few percent at 24 degrees (r45as75, r15as80): the fitted lobe is spent there and
CarPaint2's constant diffuse term stays as bright as at the face, where real flake
paints darken. A per-paint darkening that rises smoothly from FLOP_FROM to FLOP_TO
degrees brings the flop reading to the device and leaves every reading below FLOP_FROM
unchanged. Lobe refits cannot do this (the flop ratio does not move with the lobes).

It is applied to the colour table (columns of refracted half-angle past FLOP_FROM),
which every renderer reads (Cycles, EEVEE, the baked standard material), so no kernel
change is needed; the lobes are spent there, so scaling the table equals scaling the
diffuse term. The fit uses the same factor on the whole shading term, so it predicts
exactly what renders.

Limits, stated wherever it is reported: one reading constrains it (the strength differs
per paint, 0-67 %), so the curve between 24 and 33 degrees and beyond is not validated;
the packed original keeps the file's table.
"""

from __future__ import annotations

import math

import numpy as np

FLOP_FROM = 24.0     # degrees of refracted half-angle: no change below
FLOP_TO = 33.0       # 63 % of the strength here (the MA-T12 flop geometry r45as110), all by ~38
SHARP = 3.0
MAX_DARKENING = 0.9
MIN_DARKENING = 0.01  # below this the paint is left as the file has it


def shape(theta_h_deg):
    """0 below FLOP_FROM, a smooth rise to 0.63 at FLOP_TO and to 1 by about 38 degrees."""
    t = np.clip((np.asarray(theta_h_deg, np.float64) - FLOP_FROM) / (FLOP_TO - FLOP_FROM), 0.0, None)
    return 1.0 - np.exp(-(t ** SHARP))


def _model_xyz(d: dict, darkening: float) -> np.ndarray:
    from . import device_check as dc

    th = np.degrees(np.arccos(np.clip(d["nh"], -1.0, 1.0)))
    s = (d["kd"] / math.pi + dc.ct_scalar(d, d["lobes"])) * (1.0 - darkening * shape(th))
    return s[:, None] * d["base"] + d["flake"]


def fit(d: dict) -> dict:
    """The darkening (0..MAX_DARKENING) that minimises the mean squared dE00 over the
    readings, and the Y ratios (model / device) before and after at each geometry."""
    from . import colorimetry as cm

    def loss(a):
        de = cm.ciede2000(cm.xyz_to_lab(_model_xyz(d, a), d["white"]), d["dev"])
        return float(np.mean(de * de))

    lo, hi = 0.0, MAX_DARKENING
    g = (math.sqrt(5) - 1) / 2
    x1, x2 = hi - g * (hi - lo), lo + g * (hi - lo)
    f1, f2 = loss(x1), loss(x2)
    for _ in range(60):
        if f1 < f2:
            hi, x2, f2 = x2, x1, f1
            x1 = hi - g * (hi - lo)
            f1 = loss(x1)
        else:
            lo, x1, f1 = x1, x2, f2
            x2 = lo + g * (hi - lo)
            f2 = loss(x2)
    a = (lo + hi) / 2
    if loss(0.0) <= loss(a) + 1e-9:
        a = 0.0
    dev_y = d["dev_xyz"][:, 1]
    before = _model_xyz(d, 0.0)[:, 1] / dev_y
    after = _model_xyz(d, a)[:, 1] / dev_y
    th = np.degrees(np.arccos(np.clip(d["nh"], -1.0, 1.0)))
    flop = int(np.argmax(th))
    return {"darkening": float(a), "applied": a >= MIN_DARKENING,
            # What the flop reading actually lost (the strength is reached past FLOP_TO).
            "flop_geometry": d["names"][flop],
            "flop_darkening": float(1.0 - after[flop] / before[flop]),
            "from_deg": FLOP_FROM, "to_deg": FLOP_TO,
            "readings": [{"geometry": n, "theta_h": round(float(t), 2),
                          "y_ratio_before": round(float(b), 4), "y_ratio_after": round(float(c), 4)}
                         for n, t, b, c in zip(d["names"], th, before, after)],
            "constrained_by": [n for n, t in zip(d["names"], th) if t > FLOP_FROM]}


def apply_to_table(m: dict, darkening: float) -> dict:
    """m with its colour table darkened past FLOP_FROM degrees of half-angle (columns,
    texel i at (i + offset) / N of 90 degrees, as the renderers address it)."""
    table = np.asarray(m["table"], np.float64)
    n = table.shape[1]
    theta = (np.arange(n) + float(m.get("table_texel_offset", 0.0))) / n * 90.0
    factor = 1.0 - darkening * shape(theta)
    return {**m, "table": table * factor[None, :, None]}
