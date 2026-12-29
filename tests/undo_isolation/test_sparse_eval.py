# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the overlay's actual traversal and scheduling functions with a serial test pool."""

from pathlib import Path
import os
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
EVAL = HERE.parents[1] / "src/source/blender/depsgraph/intern/eval"


def native(tmp_path, sanitizer=None):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    assert compiler, "A C++20 compiler is required"
    # Retain the stage oracle and layer decision logic. Model Blender storage and
    # the full scene copy with synthetic bases, including an injected missing edit.
    flush = (EVAL / "deg_eval_flush.cc").read_text()
    engine = (EVAL / "deg_eval.cc").read_text()
    fragment = flush.split("namespace blender::deg {", 1)[1].split("}  // namespace blender::deg")[0]
    fragment += engine[engine.index("struct DepsgraphEvalState;"):
                       engine.index("void depsgraph_ensure_view_layer")]
    visibility = (EVAL / "deg_eval_visibility.cc").read_text()
    builder = EVAL.parent / "builder"
    patch = (builder / "graph_patch.cc").read_text().split("  if (plan.empty()) {", 1)[1]
    (tmp_path / "empty_patch.inc").write_text(patch.split("\n  }", 1)[0])
    rna = (EVAL.parents[2] / "makesrna/intern/rna_layer.cc").read_text()
    callback = rna[rna.index("static void rna_LayerObjects_active_object_update("):]
    (tmp_path / "active_update.inc").write_text(callback.split("\n}", 1)[0] + "\n}")
    snapshot = (builder / "graph_patch.hh").read_text()
    dynamic = snapshot[snapshot.index("struct DynamicVisibility {"):snapshot.index("struct Snapshot {")]
    (tmp_path / "dynamic.inc").write_text(dynamic)
    # Keep the coordinator, worker publication and actual incremental solver.
    # Preserve file-local defines from the merged source when stripping its includes.
    preamble = visibility.split("namespace blender::deg {", 1)[0]
    fragment += "\n".join(line for line in preamble.splitlines()
                          if line.lstrip("# ").startswith("define ")) + "\n"
    fragment += visibility[visibility.index("static void visibility_changed("):
                           visibility.index("}  // namespace blender::deg")]
    solver = (builder / "graph_patch_visibility.cc").read_text()
    fragment += "namespace patch {\n" + solver.split("namespace blender::deg::patch {", 1)[1]
    (tmp_path / "evaluation.inc").write_text(fragment)
    layer = (EVAL / "sparse_scene.inc").read_text()
    layer = layer[layer.index("namespace blender::deg::sparse"):]
    (tmp_path / "layer.inc").write_text(layer.replace('#include "sparse_scene_verify.inc"', ""))
    selection = (EVAL.parents[1] / "DEG_depsgraph_selection.hh").read_text()
    (tmp_path / "selection.inc").write_text(selection.replace('#include "BLI_span.hh"', ""))
    tag = (EVAL.parent / "depsgraph_tag.cc").read_text()
    (tmp_path / "recalc.inc").write_text(tag[tag.index("static void deg_graph_clear_id_recalc_flags"):
                                             tag.index("}  // namespace blender")])
    binary = tmp_path / "sparse_eval"
    flags = ["-O2"] if not sanitizer else ["-O1", f"-fsanitize={sanitizer}"]
    subprocess.run([compiler, "-std=c++20", "-pthread", "-Wall", "-Werror", *flags,
                    "-I", builder, "-I", EVAL, "-I", EVAL.parent, "-I", tmp_path,
                    HERE / "sparse_eval.cc", "-o", binary],
                   check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MIXAR_DEG_EVAL_")}
    result = subprocess.run([binary], env=env, text=True, capture_output=True)
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
    assert result.stderr.count("MIXAR_DEG_EVAL evaluated_ids=2\n") == 1, result.stderr
    assert result.stderr.count("result=mismatch") == 4, result.stderr
    assert result.stderr.count("stage=flush result=mismatch") == 2, result.stderr
    assert "stage=0 result=mismatch" in result.stderr
    assert result.stderr.count("result=invalid") == 1, result.stderr
    assert "stage=scene result=invalid rule=injected" in result.stderr
    assert "stage=scene result=mismatch" in result.stderr
    assert "stage=scene result=ok" in result.stderr
    assert "runtime error" not in result.stderr


def test_evaluation(tmp_path):
    native(tmp_path)


def test_replay_guards():
    import pytest
    script = runpy.run_path(str(HERE.parent / "qa/sparse_eval_e2e.py"))
    parse, compare = script["parse"], script["compare"]
    rows = []
    for kind in ("undo", "duplicate", "delete", "frame", "second_scene", "second_layer",
                 "selection", "active", "exclude", "include", "local_enter", "local_exit",
                 "third_layer", "untagged", "nested_property", "click_operator",
                 "active_collection", "active_property", "active_second_layer"):
        scene = "delta" if kind in script["DELTA_CASES"] else "copy"
        rows += [f"EVAL_BEGIN {kind}", "MIXAR_DEG_EVAL path=sparse flush_ms=2 eval_ms=3",
                 f"MIXAR_DEG_EVAL scene={scene} scene_ms=1",
                 "MIXAR_DEG_EVAL stage=flush result=ok",
                 "MIXAR_DEG_EVAL stage=scene result=ok",
                 *[f"MIXAR_DEG_EVAL stage={i} result=ok" for i in range(3)],
                 "MIXAR_DEG_EVAL clear_ms=1", "EVAL_END",
                 f'EVAL_SAMPLE {{"kind":"{kind}", "ms":7, "digest":"a"}}']
    rows.append("MIXAR_DEG_EVAL scene=copy scene_ms=1 remapped=1 fused=1")
    rows.append("EVAL_DONE")
    ref, wall, totals = parse(rows, "verify")
    assert wall["undo"] == [7] and totals["undo"] == [6]
    compare(ref, ref)
    with pytest.raises(AssertionError, match="ordered remap"):
        parse([line.replace("fused=1", "fused=0") for line in rows], "verify")
    with pytest.raises(AssertionError):
        compare(ref, ref[:-1] + [dict(ref[-1], digest="b")])
    with pytest.raises(AssertionError):
        parse(rows, "full")
    with pytest.raises(AssertionError):
        parse([line for line in rows if "stage=" not in line], "verify")
    with pytest.raises(AssertionError):
        parse(rows + ["MIXAR_DEG_EVAL stage=0 result=mismatch"], "verify")
    with pytest.raises(AssertionError, match="result=invalid"):
        parse(rows + ["MIXAR_DEG_EVAL stage=scene result=invalid rule=alias_lookup"], "verify")
    with pytest.raises(AssertionError):
        parse([line for line in rows if "stage=scene" not in line], "verify")
    with pytest.raises(AssertionError):
        parse([line.replace("scene=delta", "scene=copy") for line in rows], "sparse")


if __name__ == "__main__":
    import sys
    with tempfile.TemporaryDirectory() as tmp:
        native(Path(tmp), "address,undefined" if "--sanitize" in sys.argv else
               "thread" if "--thread" in sys.argv else None)
