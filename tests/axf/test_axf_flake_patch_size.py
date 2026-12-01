# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Flake patches of any size reach the bake's grain tile (a 512 x 512 patch over 12.8 mm
once failed the import with "cannot reshape array of size 786432 into (1024,1,1024,1,3)")."""

import numpy as np


def _patch(rows, cols, seed=3):
    return np.random.default_rng(seed).random((rows, cols, 3)).astype(np.float32)


def test_smaller_patch_is_repeated_not_reshaped():
    from mixar.modules.axf.core.flake_maps import _resample_patch

    p = _patch(512, 512)
    out = _resample_patch(p, 1024)
    assert out.shape == (1024, 1024, 3)
    assert np.array_equal(out[::2, ::2], p) and np.array_equal(out[1::2, 1::2], p)   # crisp, 2x2 texels


def test_larger_patch_is_box_averaged():
    from mixar.modules.axf.core.flake_maps import _resample_patch

    p = _patch(2048, 2048)
    out = _resample_patch(p, 1024)
    assert out.shape == (1024, 1024, 3)
    assert np.allclose(out[0, 0], p[:2, :2].mean(axis=(0, 1)))
    assert np.allclose(out.mean(), p.mean(), atol=1e-6)


def test_non_square_and_odd_sizes():
    from mixar.modules.axf.core.flake_maps import _resample_patch

    for rows, cols in ((1024, 256), (300, 700), (1024, 1024)):
        out = _resample_patch(_patch(rows, cols), 1024)
        assert out.shape == (1024, 1024, 3)
    same = _patch(1024, 1024)
    assert _resample_patch(same, 1024) is same
