# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/bmesh/operators/bmo_subdivide.cc`, upstream's file
plus the hunks fenced by `/* MIXAR-2188 begin */ ... /* MIXAR-2188 end */`
(mixar-backend#2188).

`bmesh.ops.subdivide_edges` first splits every selected edge, then fills each
face with the pattern it matched before the split (`tri_3edge` for a triangle
with three selected edges under `use_grid_fill`). A pattern reads the face's
vertices from the shared `verts` vector by position and makes each cut through
`connect_smallest_face`. Upstream's version cuts the smallest face that has
both vertices, whichever face that is. Faces on the same vertices (duplicate
faces, which `convex_hull` over a mesh that already has hull faces plus
`triangulate` leave) look the same to it, so the fill of one face cut the
other. When the cut face's own turn came it had fewer corners than its pattern
reads, the vector is re-sized to those corners without clearing, and the
entries past them still held the previous face's vertices. In
`tri_3edge_subdivide` the first cut between such vertices can succeed, the next
returns no edge, and the unchecked `BMO_edge_flag_enable(bm, nullptr, ...)`
crashed the app (4.5.5, Windows, inside an agent script). The same mix-up
reaches other unchecked results in `quad_4edge_subdivide`,
`quad_2edge_split_innervert` and the two-edge path.

The hunks give the running fill its own faces: `bmo_subdivide_edges_exec` flags
the face before its pattern runs (`FACE_FILL`), `connect_smallest_face` cuts
only a flagged face and flags the piece it cuts off, and the flags are cleared
after the pattern. On a mesh where no two faces share a cut's vertices the face
chosen is the one upstream chose.

Delete the hunks once upstream stops one face's fill from cutting another.
Replayed in the app by the QA harness (AP-2188,
`scenarios/bmesh_subdivide_duplicate_faces_e2e.py`) and headless by
`tests/qa/bmesh_subdivide_duplicate_faces_e2e.py`."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELATIVE = "source/blender/bmesh/operators/bmo_subdivide.cc"
OVERLAY = ROOT / "src" / RELATIVE
# A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of
# its own; read the main checkout's, as `settings.sh` does.
UPSTREAM_CANDIDATES = (ROOT / "upstream" / RELATIVE, ROOT.parents[1] / "upstream" / RELATIVE)
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2188 begin \*/\n.*?[ \t]*/\* MIXAR-2188 end \*/\n", re.S)
# The upstream statements two of the hunks replace.
UPSTREAM_LOOKUP = "  f = BM_vert_pair_share_face_by_len(v_a, v_b, &l_a, &l_b, true);\n"
UPSTREAM_FILL = "    pat->connectexec(bm, face, verts.data(), &params);\n"
# In file order: the flag, the lookup, the cut-off piece, the clear helper, the fill.
UPSTREAM_FOR_HUNK = ("", UPSTREAM_LOOKUP, "", "", UPSTREAM_FILL)


def _function(text: str, name: str) -> str:
    """The definition of `name` (the first use that starts a line with its return type)."""
    start = re.search(rf"^(?:static )?\w+ \*?{name}\(BMesh \*bm", text, re.M).start()
    return text[start:text.index("\n}\n", start) + 3]


def _code(hunk: str) -> str:
    return re.sub(r"/\*.*?\*/", "", hunk, flags=re.S)


def _ordered(text: str, *parts: str) -> bool:
    positions = [text.find(part) for part in parts]
    return -1 not in positions and positions == sorted(positions)


def _hunks() -> list[str]:
    ov = OVERLAY.read_text(encoding="utf-8")
    assert ov.count("/* MIXAR-2188 begin */") == ov.count("/* MIXAR-2188 end */") == len(UPSTREAM_FOR_HUNK)
    return MARKED.findall(ov)


def test_the_fill_flag_has_its_own_bit():
    flag, *_ = _hunks()
    assert "#define FACE_FILL 32\n" in flag
    ov = OVERLAY.read_text(encoding="utf-8")
    values = [int(v) for v in re.findall(r"^#define (?:SUBD_SPLIT|EDGE_PERCENT|FACE_CUSTOMFILL|ELE_INNER|"
                                         r"ELE_SPLIT|FACE_FILL) (\d+)$", ov, re.M)]
    assert sorted(values) == [1, 2, 4, 8, 16, 32]


def test_a_cut_only_goes_through_the_face_being_filled():
    _, lookup, piece, _, _ = _hunks()
    connect = _function(OVERLAY.read_text(encoding="utf-8"), "connect_smallest_face")
    assert lookup in connect and piece in connect
    # Any face around the vertex is no longer a candidate.
    assert "BM_vert_pair_share_face_by_len" not in connect
    code = _code(lookup)
    assert _ordered(
        code,
        "f = nullptr;",
        "BM_ITER_ELEM (l_iter, &iter, v_a, BM_LOOPS_OF_VERT) {",
        "if (!BMO_face_flag_test(bm, l_iter->f, FACE_FILL) || (f && l_iter->f->len >= f->len)) {",
        "continue;",
        "BM_face_vert_share_loop(l_iter->f, v_b)",
        "f = l_iter->f;",
    )
    # The piece a cut splits off belongs to the same fill.
    assert _ordered(connect, "f_new = BM_face_split(bm, f, l_a, l_b, &l_new, nullptr, false);", piece,
                    "*r_f_new = f_new;")
    assert _ordered(_code(piece), "if (f_new) {", "BMO_face_flag_enable(bm, f_new, FACE_FILL);")


def test_the_flag_is_set_for_one_pattern_and_cleared_after_it():
    *_, clear, fill = _hunks()
    ov = OVERLAY.read_text(encoding="utf-8")
    exec_fn = _function(ov, "bmo_subdivide_edges_exec")
    assert fill in exec_fn and clear not in exec_fn
    assert _ordered(
        _code(fill),
        "BMO_face_flag_enable(bm, face, FACE_FILL);",
        UPSTREAM_FILL.strip(),
        "subd_fill_flag_clear(bm, face);",
    )
    assert exec_fn.count("connectexec(") == 1
    # The clear walks from the face across shared edges to every flagged piece.
    assert _ordered(
        _code(clear),
        "static void subd_fill_flag_clear(BMesh *bm, BMFace *face)",
        "BMO_face_flag_disable(bm, face, FACE_FILL);",
        "pieces.append(face);",
        "while (!pieces.is_empty()) {",
        "l_radial = l_iter->radial_next; l_radial != l_iter;",
        "if (BMO_face_flag_test(bm, l_radial->f, FACE_FILL)) {",
        "BMO_face_flag_disable(bm, l_radial->f, FACE_FILL);",
        "pieces.append(l_radial->f);",
    )
    # Nothing else in the file sets or reads the flag.
    assert ov.count("FACE_FILL") == sum(h.count("FACE_FILL") for h in _hunks())


def test_the_overlay_is_upstream_plus_the_marked_hunks():
    """Keep the change fenced so an upstream bump is a re-copy plus re-apply."""
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    up = upstream.read_text(encoding="utf-8")
    if UPSTREAM_LOOKUP not in _function(up, "connect_smallest_face"):
        pytest.fail(
            "upstream changed connect_smallest_face: if a fill pattern can no longer cut a face "
            "other than the one it runs on (mixar-backend#2188), delete the overlay; otherwise "
            "re-copy the file and re-apply the MIXAR-2188 hunks"
        )
    ov = OVERLAY.read_text(encoding="utf-8")
    assert MIXAR_SPDX in ov
    replacements = iter(UPSTREAM_FOR_HUNK)
    unpatched = MARKED.sub(lambda _match: next(replacements), ov.replace(MIXAR_SPDX, "", 1))
    if unpatched != up:
        old, new = unpatched.splitlines(), up.splitlines()
        line = next((i for i, pair in enumerate(zip(old, new)) if pair[0] != pair[1]), min(len(old), len(new)))
        pytest.fail(
            "upstream bmo_subdivide.cc changed (first difference at upstream line "
            f"{line + 1}), or an overlay edit is not fenced: re-copy the upstream file and "
            "re-apply the MIXAR-2188 hunks",
            pytrace=False,
        )
