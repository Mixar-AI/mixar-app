# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Export of an AxF car paint with the node's edits written into it: the spectral tint
fit and the operator's contract (source level, since bpy is a mock here)."""

import ast
from pathlib import Path

import numpy as np

from mixar.modules.axf.core.edit_export import CONTROLS, _nnls, fit_spectral_tint

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "src/scripts/mixar/modules/axf/ui/operators/axf_import_ops.py"
WL = np.arange(400.0, 701.0, 10.0)


def _table(seed=0):
    """A smooth, positive spectral table [thetaD, thetaH, bands] like a reddish paint."""
    rng = np.random.default_rng(seed)
    base = 0.05 + 0.4 / (1 + np.exp(-(WL - 600) / 15))
    gain = rng.uniform(0.2, 2.0, size=(8, 8, 1))
    tilt = 1 + 0.1 * rng.standard_normal((8, 8, 1)) * (WL - 550) / 150
    return base[None, None, :] * gain * np.clip(tilt, 0.5, 1.5)


def test_neutral_tint_is_exact_and_flat():
    s, rep = fit_spectral_tint(_table(), WL, (0.5, 0.5, 0.5))
    assert np.allclose(s, 0.5, atol=1e-9)
    assert rep["max_rel"] < 1e-9


def test_coloured_tint_is_close_on_a_smooth_paint():
    s, rep = fit_spectral_tint(_table(1), WL, (1.0, 0.9, 0.8))
    assert (s >= 0).all()
    assert rep["p99_rel"] < 0.02


def test_nnls_never_returns_negative_coefficients():
    rng = np.random.default_rng(3)
    A = rng.standard_normal((40, 6))
    b = A @ np.array([1.0, -2.0, 0.5, 0.0, 3.0, -1.0])
    x = _nnls(A, b)
    assert (x >= 0).all()


def test_only_storable_controls_are_written():
    storable = {k for k, (_d, ok) in CONTROLS.items() if ok}
    assert storable == {"Tint", "Flake Strength", "Orange Peel"}
    assert not CONTROLS["Coat Reflection"][1] and not CONTROLS["Coat Roughness"][1]


def test_export_operator_offers_original_or_edits_and_warns():
    tree = ast.parse(OPS.read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "MIXIE_OT_export_axf")
    src = ast.unparse(cls)
    assert "'ORIGINAL'" in src and "'EDITED'" in src
    assert "export_with_edits" in src and "material_edits" in src
    # Exporting the original while the node is edited must warn, not stay silent.
    assert "'WARNING'" in src and "are not in it" in src
    # Unstorable edits refuse the edited export.
    assert "Cannot write these changes to AxF" in src
