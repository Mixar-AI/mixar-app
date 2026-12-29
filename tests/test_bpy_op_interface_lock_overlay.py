# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/source/blender/python/intern/bpy_operator_function.cc`: upstream's
file plus a lock guard fenced by `/* MIXAR-2058 begin */ ... /* MIXAR-2058 end */`
and the masked inspection render exception.

An ordinary `bpy.ops` call updates the view-layer depsgraph before and after the
operator. A render or bake locks the interface, and the main loop then skips
its own depsgraph update (`wm_event_do_depsgraph`) because the job thread owns
the data, but timers keep running: a timer calling `bpy.ops` evaluated the
graph the render thread was tagging and crashed in `deg_graph_flush_updates`
(mixar-backend#2058). The hunk makes `bpy_op_view_layer_update` skip the update
while the interface is locked, the same rule the main loop follows."""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "source/blender/python/intern/bpy_operator_function.cc"
OVERLAY = ROOT / "src" / REL
# A linked worktree (`<checkout>/.worktrees/<name>`) has no submodule checkout of
# its own; read the main checkout's, as `settings.sh` does.
UPSTREAM_CANDIDATES = (Path(os.environ.get("MIXAR_UPSTREAM_DIR", ROOT / "upstream")) / REL, ROOT / "upstream" / REL,
                       ROOT.parents[1] / "upstream" / REL,
                       ROOT.parents[1] / "mixar-texture-painting/upstream" / REL)
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2058 begin \*/\n.*?[ \t]*/\* MIXAR-2058 end \*/\n\n", re.S)
GUARD = "  if (CTX_wm_manager(C) && CTX_wm_interface_locked(C)) {\n    return;\n  }\n"


def _function(text: str, name: str) -> str:
    start = text.index(f" {name}(bContext *C)\n{{")
    start = text.rindex("\n", 0, start) + 1
    return text[start:text.index("\n}\n", start) + 3]


def test_view_layer_update_returns_first_while_the_interface_is_locked():
    body = _function(OVERLAY.read_text(encoding="utf-8"), "bpy_op_view_layer_update")
    guard = body.find(GUARD)
    assert guard != -1
    for call in ("BKE_main_view_layers_synced_ensure", "BKE_scene_ensure_depsgraph",
                 "BKE_scene_graph_update_tagged", "DEG_make_active"):
        assert guard < body.index(call), call


def test_masked_render_synchronizes_without_evaluating_the_private_viewport():
    source = OVERLAY.read_text()
    call = source[source.index("static PyObject *bpy_op_fn_call("):]
    pre = call[:call.index("std::optional<wmOperatorStatus> result")]
    assert 'STREQ(self->idname, "RENDER_OT_render")' in pre
    assert "render_scene->runtime->inspection_hidden" in pre
    assert "BKE_main_view_layers_synced_ensure(" in pre
    prepare, ordinary = pre.split("if (inspection) {", 1)[1].split("\n  else {", 1)
    sync = prepare.index("!BKE_main_view_layers_synced_ensure(")
    assert prepare.index("!BLI_thread_is_main()") < sync
    assert prepare.index("CTX_wm_interface_locked(C)") < sync
    assert sync < prepare.index("render_scene->view_layers") < prepare.index("object_bases_array()")
    for cache in ("BKE_collection_object_cache_get", "BKE_collection_object_cache_instanced_get"):
        assert f"{cache}(render_scene->master_collection)" in prepare
    assert "bpy_op_view_layer_update(C)" not in prepare
    assert "bpy_op_view_layer_update(C);" in ordinary
    assert "if (!inspection && (*result & OPERATOR_FINISHED)" in call


def test_the_overlay_is_upstream_plus_the_marked_hunk():
    """Keep the change fenced so an upstream bump is a re-copy plus re-apply."""
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    up = upstream.read_text(encoding="utf-8")
    if "interface_locked" in _function(up, "bpy_op_view_layer_update"):
        pytest.fail("upstream now skips the update while locked: delete the overlay")
    ov = OVERLAY.read_text(encoding="utf-8")
    assert ov.count("/* MIXAR-2058 begin */") == ov.count("/* MIXAR-2058 end */") == 1
    assert MIXAR_SPDX in ov
    methods = OVERLAY.with_name("bpy_operator_methods.inc").read_text()
    ov = ov.replace('#include "bpy_operator_methods.inc"\n', methods[methods.index("/* ---"):])
    unpatched = MARKED.sub("", ov.replace(MIXAR_SPDX, "", 1))
    unpatched = re.sub(r"/\* MIXAR inspection includes begin \*/.*?"
                       r"/\* MIXAR inspection includes end \*/\n", "", unpatched, count=1, flags=re.S)
    unpatched = re.sub(r"  /\* MIXAR inspection begin \*/.*?  /\* MIXAR inspection end \*/",
                       "  bpy_op_view_layer_update(C);", unpatched, count=1, flags=re.S)
    unpatched = re.sub(r"  /\* MIXAR inspection: [^\n]*\n  if \(!inspection && ",
                       "  if (", unpatched, count=1)
    if unpatched != up:
        pytest.fail(
            "upstream bpy_operator_function.cc changed, or an overlay edit is not fenced: "
            "re-copy the upstream file and re-apply the interface lock and inspection guards",
            pytrace=False,
        )
