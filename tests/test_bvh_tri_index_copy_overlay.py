# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/blenkernel/intern/bvh.cc`, upstream's file plus the
hunk fenced by `/* MIXAR-2226 begin */ ... /* MIXAR-2226 end */` in
`add_mesh_faces` (mixar-backend#2226).

For an all-triangle mesh (an imported glTF, say) upstream handed Embree the
mesh's own `corner_verts` array as the tree's index buffer
(`rtcSetSharedGeometryBuffer`). The tree lives in a `SharedCache` on the mesh
runtime that every copy of the mesh shares (original and evaluated), but a copy
can move to a new corner array without that cache being re-tagged: Python's
`Mesh.loops` un-shares it through `corner_verts_for_write()`. When the
evaluated copy that still held the old array was freed (the next depsgraph
re-copy), the cached tree pointed at freed memory, and
`Object.closest_point_on_mesh` read garbage indices and crashed in
`closest_point_fn` / `closest_on_tri_to_point_v3`. The hunk copies the indices
into a buffer the tree owns, as upstream already does for every other mesh.

Delete the hunk once upstream stops sharing the corner array. Replayed in the
app by the QA harness (AP-2226, `scenarios/closest_point_stale_bvh_e2e.py`)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "source/blender/blenkernel/intern/bvh.cc"
OVERLAY = ROOT / "src" / REL
# A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of
# its own; read the main checkout's, as `settings.sh` does.
UPSTREAM_CANDIDATES = (ROOT / "upstream" / REL, ROOT.parents[1] / "upstream" / REL)
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2226 begin \*/\n.*?[ \t]*/\* MIXAR-2226 end \*/\n", re.S)
# The upstream statement the fenced block replaces.
UPSTREAM_STATEMENT = (
    "    rtcSetSharedGeometryBuffer(geom_id,\n"
    "                               RTC_BUFFER_TYPE_INDEX,\n"
    "                               0,\n"
    "                               RTC_FORMAT_UINT3,\n"
    "                               corner_verts.data(),\n"
    "                               0,\n"
    "                               sizeof(int3),\n"
    "                               corner_verts.cast<int3>().size());\n"
)


def _hunk(text: str) -> str:
    match = MARKED.search(text)
    assert match, "the MIXAR-2226 hunk is missing"
    return match.group(0)


def test_triangle_indices_are_copied_into_a_tree_owned_buffer():
    ov = OVERLAY.read_text(encoding="utf-8")
    assert ov.count("/* MIXAR-2226 begin */") == ov.count("/* MIXAR-2226 end */") == 1
    code = re.sub(r"/\*.*?\*/", "", _hunk(ov), flags=re.S)
    assert "rtcSetNewGeometryBuffer(" in code
    assert "RTC_BUFFER_TYPE_INDEX" in code
    assert ".copy_from(tris)" in code
    # The hunk sits in the all-triangles branch of the whole-mesh builder.
    branch = ov.index("  if (all_faces_are_triangles(mesh)) {\n")
    assert branch < ov.index("/* MIXAR-2226 begin */") < ov.index("  else {\n", branch)


def test_no_tree_shares_a_mesh_array():
    """A shared buffer is only safe while the mesh that owns it outlives the cached tree."""
    ov = OVERLAY.read_text(encoding="utf-8")
    assert "rtcSetSharedGeometryBuffer(" not in ov


def test_the_overlay_is_upstream_plus_the_marked_hunk():
    """Keep the change fenced so an upstream bump is a re-copy plus re-apply."""
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    up = upstream.read_text(encoding="utf-8")
    if UPSTREAM_STATEMENT not in up:
        pytest.fail(
            "upstream changed add_mesh_faces: if it no longer shares corner_verts as the tree's "
            "index buffer (mixar-backend#2226), delete the overlay; otherwise re-copy the file "
            "and re-apply the MIXAR-2226 hunk"
        )
    ov = OVERLAY.read_text(encoding="utf-8")
    assert MIXAR_SPDX in ov
    unpatched = MARKED.sub(UPSTREAM_STATEMENT, ov.replace(MIXAR_SPDX, "", 1), count=1)
    if unpatched != up:
        old, new = unpatched.splitlines(), up.splitlines()
        line = next(
            (i for i, pair in enumerate(zip(old, new)) if pair[0] != pair[1]), min(len(old), len(new))
        )
        pytest.fail(
            "upstream bvh.cc changed (first difference at upstream line "
            f"{line + 1}), or an overlay edit is not fenced: re-copy the upstream file and "
            "re-apply the MIXAR-2226 hunk",
            pytrace=False,
        )
