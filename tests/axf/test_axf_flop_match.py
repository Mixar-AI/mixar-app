# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Match Flop Reading: the darkening shape, the colour-table change and the import option."""

from pathlib import Path

import numpy as np

def test_flop_match_changes_only_the_flop():
    """Match Flop Reading darkens the colour table past 24 degrees of half-angle only."""
    from mixar.modules.axf.core import flop_match as fl

    assert fl.shape(20.0) == 0.0 and fl.shape(24.0) == 0.0
    assert 0.0 < fl.shape(28.0) < fl.shape(33.0) <= 1.0
    table = np.ones((8, 64, 3))
    m = {"table": table, "table_texel_offset": 0.5}
    out = fl.apply_to_table(m, 0.6)["table"]
    theta = (np.arange(64) + 0.5) / 64 * 90.0
    assert np.allclose(out[:, theta < 24.0], 1.0)
    assert np.allclose(fl.shape(33.0), 1 - np.exp(-1))          # 63 % of the strength at the flop
    assert (out[:, theta > 40.0] < 0.42).all() and (out >= 0.4 - 1e-9).all()
    assert np.allclose(fl.apply_to_table(m, 0.0)["table"], table)


def test_match_flop_is_an_opt_in_import_option():
    src = (Path(__file__).resolve().parents[2] / "src/scripts/mixar/modules/axf/ui/operators/axf_import_ops.py").read_text(encoding="utf-8")
    assert "match_flop: BoolProperty" in src and "match_flop=self.match_flop" in src
    i = src.index("match_flop: BoolProperty")
    assert "default=False" in src[i:i + 900]
