# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path


def test_region_projection_does_not_require_a_gpu_context():
    source = (Path(__file__).resolve().parents[1] /
              "src/source/blender/editors/space_view3d/view3d_view.cc").read_text()
    body = source.split("void view3d_winmatrix_set(", 1)[1].split("\n}", 1)[0]
    assert "GPU_matrix_" not in body
    compact = "".join(body.split())
    for builder in ("orthographic_m4", "perspective_m4"):
        assert f"{builder}(rv3d->winmat," in compact
