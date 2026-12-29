# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Virtual thetaI flake slices (NumThetaI < NumThetaF): the decoder rule shared by Cycles,
EEVEE and the Python evaluators, and X-Rite's offset table kept identical in all three."""

import re
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "src/intern/cycles/kernel/closure/bsdf_axf_carpaint.h"
EEVEE = ROOT / "src/source/blender/gpu/shaders/material/gpu_shader_material_axf_carpaint_lib.bsl.hh"


def _offsets_in(path):
    text = path.read_text(encoding="utf-8")
    block = text.split("AXF_FLAKE_OFFSET_PAIRS 45", 1)[1].split("};", 1)[0]
    return [float(x) for x in re.findall(r"\d\.\d{10}", block)]


def test_offset_table_is_identical_in_python_cycles_and_eevee():
    from mixar.modules.axf.core.flake_virtual import OFFSETS, PAIRS

    assert len(OFFSETS) == 90 and PAIRS == 45
    assert _offsets_in(KERNEL) == list(OFFSETS)
    assert _offsets_in(EEVEE) == list(OFFSETS)


def test_virtual_bins_read_the_stored_rows():
    from mixar.modules.axf.core.flake_virtual import is_virtual, stored_row, virtual_rows

    m = {"num_theta_f": 24, "num_theta_i": 12}
    assert is_virtual(m)
    assert [stored_row(m, d) for d in range(6)] == [0, 0, 1, 1, 2, 2]
    assert virtual_rows(m, 6) == 12                       # 6 stored rows: 12 virtual bins
    same = {"num_theta_f": 14, "num_theta_i": 14}
    assert not is_virtual(same) and stored_row(same, 5) == 5 and virtual_rows(same, 7) == 7
    assert not is_virtual({"num_theta_f": 14, "num_theta_i": 0})


def test_shifted_patch_wraps_by_the_bin_offset():
    from mixar.modules.axf.core.flake_virtual import offset, shifted_patch

    p = np.arange(16 * 16, dtype=np.float64).reshape(16, 16)
    s = shifted_patch(p, 0, transpose=False)
    ou, ov = offset(0)
    r, c = round(ov * 16) % 16, round(ou * 16) % 16
    assert s[0, 0] == p[r, c]                             # reading (u + ou, v + ov)
    assert sorted(s.ravel()) == sorted(p.ravel())         # a shift, nothing lost
    t = shifted_patch(p, 0, transpose=True)
    assert t[0, 0] == p.T[r, c]
    assert shifted_patch(np.zeros((8, 4)), 3, transpose=True).shape == (8, 4)   # non-square kept


def test_device_check_evaluator_reads_virtual_bins():
    """The CPU evaluator (device check, fits) maps virtual bin d to stored row d * NI / NF."""
    from mixar.modules.axf.core import model_eval

    lut = np.array([[0, 1], [2, 3]])
    means = np.array([[1.0], [2.0], [3.0], [4.0]])
    m = {"lut": lut, "num_theta_f": 4, "num_theta_i": 2}
    bin_w = (np.pi / 2) / 4
    # thetaD in virtual bin 2 reads stored row 1 (2 * 2 / 4); thetaH in bin 0.
    v = model_eval._flake_mean(m, means, 0.0, 2 * bin_w)
    assert np.allclose(v, 3.0)
    # Without virtual slices the same angle is bin 2: past the 2 stored rows, no flakes.
    plain = dict(m, num_theta_i=4)
    assert np.allclose(model_eval._flake_mean(plain, means, 0.0, 2 * bin_w), 0.0)


def test_kernel_and_eevee_use_the_same_virtual_rule():
    for path in (KERNEL, EEVEE):
        src = path.read_text(encoding="utf-8")
        assert "num_theta_i" in src
        assert re.search(r"\* p(->|\.)num_theta_i\) / p(->|\.)num_theta_f", src)   # stored row
        assert src.count("& 1) == 1") >= 2                                         # odd bins transpose
