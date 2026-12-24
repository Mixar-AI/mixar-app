# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2131 subdivision out-of-memory overlays (mixar-backend#2131).

OpenSubdiv throws ``std::bad_alloc`` when its stencil tables do not fit in
memory. ``evaluator_impl.cc`` catches it and returns null, ``eval_output.h``
frees its half-made copies, and the two Subdivision Surface paths (``mesh_wrapper.cc``, ``MOD_subsurf.cc``) keep the
coarse mesh. Running-app proof: ``tests/qa/subdivision_oom_e2e.py``.
"""

import hashlib
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EVALUATOR = "intern/opensubdiv/internal/evaluator/evaluator_impl.cc"
OUTPUT = "intern/opensubdiv/internal/evaluator/eval_output.h"
WRAPPER = "source/blender/blenkernel/intern/mesh_wrapper.cc"
SUBSURF = "source/blender/modifiers/intern/MOD_subsurf.cc"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2131 begin \*/\n.*?[ \t]*/\* MIXAR-2131 end \*/\n", re.S)
# Retained drawing keeps its own lines in the wrapper file.
DRAW_RETAIN = {WRAPPER: (
    '#include "BLI_mixar_draw_retain.hh"\n',
    "      ++draw_retain::batch; /* MIXAR: Even a release build must expire the old wrapper. */\n",
    """\
  /* MIXAR: A CPU reader can install a tessellation without a graph update.
   * Invalidate under the lock before replacing mesh_eval or publishing SUBD. */
  ++draw_retain::batch;
""",
)}
CREATE = "OpenSubdiv_Evaluator *openSubdiv_createEvaluatorFromTopologyRefiner("
# The upstream function the overlay rewrites. When a new pin changes it, port
# the change into ``create_evaluator`` and update this hash.
UPSTREAM_CREATE_SHA256 = "fac4c45927c92fd0332fb52eadcb49464422b379c105c727cd569a7de553db69"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _overlay(rel: str) -> str:
    return _read(ROOT / "src" / rel)


def _upstream(rel: str) -> str:
    pinned = os.environ.get("MIXAR_UPSTREAM_DIR")
    for base in ([Path(pinned)] if pinned else []) + [ROOT / "upstream", ROOT.parents[1] / "upstream"]:
        if (base / rel).exists():
            return _read(base / rel)
    pytest.skip("no upstream checkout")


def _unmarked(rel: str) -> str:
    overlay = _overlay(rel)
    assert overlay.count(MIXAR_SPDX) == 1
    for hunk in DRAW_RETAIN.get(rel, ()):
        assert overlay.count(hunk) == 1
        overlay = overlay.replace(hunk, "")
    return MARKED.sub("", overlay.replace(MIXAR_SPDX, "", 1))


@pytest.mark.parametrize("rel", [OUTPUT, WRAPPER, SUBSURF])
def test_overlays_only_add_marked_hunks(rel):
    # Each guard is followed by the blank line that precedes the next statement.
    upstream = _upstream(rel)
    assert re.sub(r"\n\n+", "\n\n", _unmarked(rel)) == re.sub(r"\n\n+", "\n\n", upstream)


def test_evaluator_only_replaces_the_create_function():
    upstream = _upstream(EVALUATOR)
    start = upstream.index(CREATE)
    assert _unmarked(EVALUATOR) == upstream[:start]
    assert hashlib.sha256(upstream[start:].encode()).hexdigest() == UPSTREAM_CREATE_SHA256


def test_running_out_of_memory_resets_the_refiner():
    """The refiner is cached with the mesh; OpenSubdiv will not refine it twice."""
    overlay = _overlay(EVALUATOR)
    handler = overlay[overlay.index("catch (const std::bad_alloc &)"):]
    assert handler.index("refiner->Unrefine();") < handler.index("return nullptr;")
    # Nothing built before the failure may be held by a raw owning pointer.
    body = overlay[overlay.index("static OpenSubdiv_Evaluator *create_evaluator("):overlay.index(CREATE)]
    assert "delete" not in body


def test_evaluator_copies_are_freed_when_the_constructor_throws():
    overlay = _overlay(OUTPUT)
    start = overlay.index("struct FreeOnThrow {")
    created = overlay.index("src_data_ = SRC_VERTEX_BUFFER::Create(")
    assert overlay.index("free_on_throw{this};", start) < created
    assert overlay.index("free_on_throw.output = nullptr;") > created
    owned = re.findall(r"^    delete (\w+);", overlay[overlay.index("~VolatileEvalOutput() override"):], re.M)
    for name in set(owned) - {"src_vertex_data_", "face_varying_evaluator"}:  # not made by the constructor
        assert f"    {name} = nullptr;" in overlay[:created]
        assert f"delete output->{name};" in overlay[start:created]


@pytest.mark.parametrize("rel,call,null,first_use", [
    (WRAPPER, "Mesh *subdiv_mesh = subdiv::subdiv_to_mesh(", "if (subdiv_mesh == nullptr)", "*subdiv_mesh,"),
    (SUBSURF, "result = subdiv_as_mesh(smd, ctx, mesh, subdiv);", "if (result == nullptr)", "*result,"),
])
def test_missing_result_is_handled_before_use(rel, call, null, first_use):
    overlay = _overlay(rel)
    start = overlay.index(call)
    guard = overlay[overlay.index(null, start):overlay.index(first_use, start)]
    assert "CustomData_free_layers(&mesh->corner_data, CD_NORMAL);" in guard
    assert "return" in guard


def test_apply_keeps_the_modifier():
    assert "return (ctx->flag & MOD_APPLY_TO_ORIGINAL) ? nullptr : mesh;" in _overlay(SUBSURF)
