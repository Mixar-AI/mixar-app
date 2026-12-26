# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""The selection proof requires native evidence, even when all RNA flags are false."""
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from mixar.modules.operation_history.core import capture_service, capture_snapshot


def test_evaluated_recalc_rule(tmp_path):
    compiler = shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("Standalone C++ compiler required")
    # Only the flag declarations are stubbed. Compile the actual predicate, including
    # its unsigned complement, without building Blender or needing generated headers.
    (tmp_path / "DNA_ID.h").write_text("""
namespace blender {
enum : unsigned {
  ID_RECALC_SELECT = 1u << 9,
  ID_RECALC_BASE_FLAGS = 1u << 10,
  ID_RECALC_SYNC_TO_EVAL = 1u << 13,
};
}
""")
    source = tmp_path / "check.cc"
    source.write_text("""
#include "bpy_mixar_recalc.hh"
using namespace blender;
constexpr bool check() {
  for (unsigned mask = 0; mask < 8; ++mask) {
    const unsigned bits = ((mask & 1) ? ID_RECALC_SELECT : 0u) |
                          ((mask & 2) ? ID_RECALC_BASE_FLAGS : 0u) |
                          ((mask & 4) ? ID_RECALC_SYNC_TO_EVAL : 0u);
    if (mixar_selection_only(bits, true) != bool(mask & 1)) return false;
    if (mixar_selection_only(bits, false) != (mask > 0 && mask < 4)) return false;
    for (unsigned i = 0; i < 32; ++i) {
      const unsigned extra = 1u << i;
      if (extra == ID_RECALC_SELECT || extra == ID_RECALC_BASE_FLAGS ||
          extra == ID_RECALC_SYNC_TO_EVAL) continue;
      if (mixar_selection_only(bits | extra, true) ||
          mixar_selection_only(bits | extra, false)) return false;
    }
  }
  return true;
}
static_assert(check());
""")
    intern = Path(__file__).resolve().parents[1] / "src/source/blender/python/intern"
    subprocess.run([compiler, "-std=c++17", "-fsyntax-only", "-I", str(tmp_path),
                    "-I", str(intern), str(source)], check=True)


def graph(selection, *tags):
    evaluated = NS(original=NS(bl_rna=NS(identifier="Scene")), selection=selection)
    update = NS(id=evaluated, is_updated_transform=False, is_updated_geometry=False,
                is_updated_shading=False)
    return NS(updates=[update], id_type_updated=tags.__contains__)


def snapshot(op, uid, token=None, evaluated=None):
    if op == "history":
        return object(), []
    assert op == "selection"
    return evaluated.selection


def test_scene_only_click_never_arms_or_postpones_history(monkeypatch):
    scene = NS(session_uid=10)
    native = Mock(side_effect=snapshot)
    live = capture_snapshot.Baseline(scene, native)
    monkeypatch.setattr(capture_service, "_prev", {10: live})
    arm = Mock()
    monkeypatch.setattr(capture_service, "_mark_dirty_scene", arm)
    for _ in range(30):
        capture_service._on_depsgraph(scene, graph(True, "SCENE", "OBJECT"))
    assert not live.broad and not live.pending
    assert native.call_count == 31
    live.pending["earlier move"] = {}
    capture_service._on_depsgraph(scene, graph(True, "SCENE"))
    assert "earlier move" in live.pending and not live.broad
    arm.assert_not_called()
    capture_service._on_depsgraph(scene, graph(False, "SCENE"))
    assert live.broad
    capture_service._on_depsgraph(scene, graph(True, "SCENE", "OBJECT"))
    assert live.broad
    arm.assert_called_once_with(scene)


@pytest.mark.parametrize("tag", ["WORLD", "COLLECTION", "NODETREE", "MATERIAL"])
def test_selection_cannot_mask_other_changes(tag):
    scene = NS(session_uid=10)
    live = capture_snapshot.Baseline(scene, snapshot)
    assert live.note(scene, graph(True, "SCENE", tag)) and live.broad


def test_unreported_object_and_mixed_waves_are_broad():
    scene = NS(session_uid=10)
    wave = graph(False, "SCENE", "OBJECT")
    for updates in ([], wave.updates, graph(True).updates + wave.updates):
        live = capture_snapshot.Baseline(scene, snapshot)
        wave.updates = updates
        assert live.note(scene, wave) and live.broad


@pytest.mark.parametrize("changed", [True, False])
def test_preview_revision_avoids_native_iterator_on_click_and_move(changed, monkeypatch):
    from mixar.modules.space_mixie_chat.core import inspection_capture, preview_render

    class Graph:
        mode = "VIEWPORT"

        @property
        def updates(self):
            pytest.fail("Even bool(updates) searches up to every ID in the graph")

    asked = []

    def native(what, _arg, graph):
        asked.append((what, graph))
        return changed

    graph = Graph()
    monkeypatch.setattr(inspection_capture, "_native", lambda: native)
    monkeypatch.setattr(preview_render, "_revision", 0)
    preview_render._changed(None, graph)
    assert asked == [("changed", graph)]
    assert preview_render._revision == int(changed)


def test_selection_does_not_hide_a_frame_change():
    scene = NS(session_uid=10, frame_current_final=5.0)
    live = capture_snapshot.Baseline(scene, snapshot)
    scene.frame_current_final = 6.0
    assert live.note(scene, graph(True, "SCENE")) and live.broad


@pytest.mark.parametrize("scene_first", [True, False])
def test_unrelated_move_cannot_mask_a_scene_edit(scene_first):
    from test_python_hot_paths import Snapshot, wave

    scene = NS(session_uid=10)
    native = Snapshot()
    live = capture_snapshot.Baseline(scene, native)
    mixed = graph(False, "SCENE", "OBJECT")
    mixed.updates.insert(int(scene_first), wave(1).updates[0])
    assert live.note(scene, mixed) and live.broad
    # A second, unreported edit must be included in the broad diff.
    native.rows["B"] = native.rows["A"]
    assert live.drain(scene)[1]["created"] == ["B"]
