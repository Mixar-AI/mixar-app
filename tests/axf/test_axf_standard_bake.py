# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Bake to Standard Material: the numpy fit (no Blender) and the operator's contract
(source level, since bpy is a mock here)."""

import ast
import math
from pathlib import Path

import numpy as np

from mixar.modules.axf.core import standard_fit as sf

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "src/scripts/mixar/modules/axf/ui/operators/axf_standard_ops.py"
BAKE = ROOT / "src/scripts/mixar/modules/axf/core/standard_bake.py"


def _paint(colour=(0.6, 0.05, 0.05), kd=0.6, lobe=(0.3, 0.25, 0.04)):
    """A minimal RGB CarPaint2 model: a flat colour table, one Cook-Torrance lobe."""
    return {"kd": kd, "ior": 1.5, "refractive": True, "lobes": np.array([lobe], float),
            "table": np.tile(np.asarray(colour, float), (16, 16, 1)),
            "table_space": "srgb_e", "table_texel_offset": 0.5}


def test_principled_model_is_physical():
    L, V, _ = sf._directions()
    white = sf.principled_cos(L, V, (1.0, 1.0, 1.0), 0.0, 0.5, 1.5)
    assert np.isfinite(white).all() and (white >= 0).all()
    alb = sf.principled_albedo((0.8, 0.8, 0.8), 1.0, sf.VIEW_DEG, 1.5)
    assert (alb < 0.8 + 1e-9).all() and (alb > 0.5).all()


def test_directions_include_a_dense_ring_around_the_mirror():
    L, V, peak = sf._directions()
    assert peak.sum() > 0 and (~peak).sum() > 0
    # Every peak light's half vector with its view is within 30 degrees of the normal.
    h = L[peak] + V[peak]
    h /= np.linalg.norm(h, axis=1, keepdims=True)
    assert (np.degrees(np.arccos(np.clip(h[:, 2], -1, 1))) < 30.0).all()


def test_fit_recovers_a_red_paint_and_honours_tint():
    m = _paint()
    fit = sf.fit_standard(m)
    b = np.asarray(fit["base_color"])
    assert b[0] > 5 * b[1] and b[0] > 5 * b[2]          # red stays red
    assert 0.0 <= fit["metallic"] <= 1.0 and 0.02 <= fit["roughness"] <= 1.0
    assert fit["coat_weight"] == 1.0 and fit["coat_roughness"] == 0.0 and fit["coat_ior"] == 1.5
    assert math.isfinite(fit["de_median"]) and fit["de_median"] < 10
    tinted = sf.fit_standard(m, tint=(0.5, 0.5, 0.5))
    assert np.asarray(tinted["base_color"]).sum() < b.sum()


def test_operator_contract():
    src = OPS.read_text(encoding="utf-8")
    tree = ast.parse(src)
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
    assert {"MIXIE_OT_axf_bake_standard", "MIXIE_OT_axf_switch_material"} <= names
    # The fit runs off the main thread: a modal timer waits for it.
    assert "event_timer_add" in src and "RUNNING_MODAL" in src and "'UNDO'" in src
    bake = BAKE.read_text(encoding="utf-8")
    assert "threading.Thread" in bake
    # The AxF material taken out of the slots must survive a save.
    assert "use_fake_user = True" in bake
