# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Make Tileable: SVBRDF scans that are plain crops get their slow drift evened out and
the break between repeats covered from the same scan (core/svbrdf_tileable.py)."""

from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
AXF = ROOT / "src/scripts/mixar/modules/axf"


def _periodic_field(h, w, seed, sigma=1.5):
    """Smooth random field that tiles exactly (blurred in Fourier space)."""
    rng = np.random.default_rng(seed)
    f = np.fft.fft2(rng.standard_normal((h, w)))
    ky, kx = np.meshgrid(np.fft.fftfreq(h), np.fft.fftfreq(w), indexing="ij")
    f *= np.exp(-2 * (np.pi * sigma) ** 2 * (kx ** 2 + ky ** 2))
    a = np.real(np.fft.ifft2(f))
    return (a - a.mean()) / a.std()


def _scan(h=360, w=480, crop=True, drift=0.0):
    """An SVBRDF dict like read_svbrdf's. crop: cut out of a bigger tiling field, so the
    edges are unrelated (a Pantora crop); drift: brightness ramp left -> right."""
    big = (h * 2, w * 2) if crop else (h, w)
    base = _periodic_field(*big, seed=1)[:h, :w]
    tilt = np.clip(0.2 * _periodic_field(*big, seed=2)[:h, :w], -0.9, 0.9)
    ramp = 1.0 + drift * np.linspace(-0.5, 0.5, w)[None, :]
    kd = (0.2 + 0.05 * base)[..., None] * ramp[..., None] * np.ones(3)
    n = np.stack([np.zeros_like(tilt), tilt, np.sqrt(1 - tilt ** 2)], -1)
    return {"diffuse": kd, "specular": 0.5 * kd, "lobes": np.full((h, w, 3), 0.3),
            "normal": n, "angle": np.zeros((h, w)), "size_mm": (12.0, 9.0), "name": "t"}


def test_a_crop_becomes_tileable_and_keeps_its_size():
    from mixar.modules.axf.core.svbrdf_tileable import _features, edge_ratio, make_tileable

    m = _scan()
    before = edge_ratio(_features(m))
    out, info = make_tileable(m)
    assert max(before) > 2.0                                # a crop: edges unrelated
    assert max(info["worst_after"]) < 0.6 * max(info["worst_before"])
    assert max(edge_ratio(_features(out))) < 1.3            # the repeat no longer breaks
    for k in ("diffuse", "specular", "lobes", "normal", "angle"):
        assert out[k].shape == m[k].shape
    assert out["size_mm"] == m["size_mm"]
    assert np.allclose(np.linalg.norm(out["normal"], axis=-1), 1.0, atol=1e-6)
    assert 0.1 < info["texels_replaced"] / info["texels"] < 0.35


def test_the_input_is_not_modified():
    from mixar.modules.axf.core.svbrdf_tileable import make_tileable

    m = _scan()
    copy = {k: np.array(v, copy=True) for k, v in m.items() if isinstance(v, np.ndarray)}
    make_tileable(m)
    assert all(np.array_equal(m[k], v) for k, v in copy.items())


def test_a_tileable_scan_is_left_alone():
    from mixar.modules.axf.core.svbrdf_tileable import make_tileable

    m = _scan(crop=False)
    out, info = make_tileable(m)
    assert info["skipped"] == "already_tileable" and out is m


def test_slow_brightness_drift_is_evened_out():
    from mixar.modules.axf.core.svbrdf_tileable import make_tileable

    m = _scan(drift=0.4)                                    # 40 % brighter on the right
    out, info = make_tileable(m)
    cols = out["diffuse"].mean((0, 2))
    k = len(cols) // 8
    assert abs(cols[-k:].mean() - cols[:k].mean()) / cols.mean() < 0.05
    assert info["flatten"]["diffuse_drift"] > 0.2


def test_import_contract():
    imp = (AXF / "core/blender_import.py").read_text(encoding="utf-8")
    assert "m, tile_info = _tileable(m)" in imp and "mat[PROP_TILEABLE] = json.dumps(tile_info)" in imp
    ops = (AXF / "ui/operators/axf_import_ops.py").read_text(encoding="utf-8")
    assert "make_tileable=self.make_tileable" in ops
