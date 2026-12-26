# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone regression tests. No GUI, Blender executable, or backend required."""
from contextlib import nullcontext
import copy
import importlib.util
import json
from pathlib import Path
import random
import subprocess
import sys
from types import SimpleNamespace

import pytest

import bench_metrics as metrics
import bench_actions as actions
import bench_driver as driver


def load(name):
    spec = importlib.util.spec_from_file_location("bench_" + name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = load("run")
compare = load("compare")
scene = load("make_scene")


def test_mesh_and_images(tmp_path):
    args = scene.options(["--out", str(tmp_path / "big.blend")])
    assert (args.objects, args.polygons, args.materials) == (30000, 6000000, 800)
    args = scene.options(["--production", "--out", str(tmp_path / "layers.blend")])
    assert (args.objects, args.materials, args.production) == (29339, 823, True)
    args = scene.options(["--out", str(tmp_path / "tiny.blend"), "--small", "--objects", "7",
                          "--two-scenes", "--packed-mb", "0"])
    assert args.objects == 7 and args.two_scenes and args.packed_mb == 0
    for count in (0, 1, 7, 200, 201):
        v, faces = scene.grid(count)
        assert len(faces) == count
        assert all(len(set(face)) == 4 and max(face) < len(v) for face in faces)
    chunks = list(scene.noise_chunks(1, random.Random(1)))
    assert len(chunks[0]) == 2**20 + 18
    assert chunks == list(scene.noise_chunks(1, random.Random(1)))


def test_production_distribution():
    from collections import Counter

    counts = Counter(scene.production_block(i) for i in range(29339))
    assert counts.pop(None) == 5 and len(counts) == 244 and max(counts.values()) == 703
    depths = []
    for i in range(29339):
        parent = scene.production_parent(i)
        depths.append(0 if parent is None else depths[parent] + 1)
    assert depths.count(0) == 12 and max(depths) == 5


def test_meter(monkeypatch):
    monkeypatch.setattr(metrics, "rss", lambda: 2**20)
    monkeypatch.setattr(metrics.time, "perf_counter", lambda: 0)
    meter = metrics.Meter("move_one")
    for x in (.1, .21, .22, .48):
        meter.tick(x)
    meter.ops = list(range(1, 21))
    r = meter.finish()
    assert r["frozen_ms"] == pytest.approx(370)
    assert r["longest_gap_ms"] == pytest.approx(260)
    assert (r["p50_ms"], r["p95_ms"], r["peak_rss_mb"]) == (10.5, 19, 1)
    with pytest.raises(ValueError):
        metrics.distribution([])


def test_agent_burst_ten_pushes_same_callback(monkeypatch):
    obj = SimpleNamespace(name="A", location=SimpleNamespace(x=0))
    monkeypatch.setattr(actions, "target", lambda: obj)
    monkeypatch.setattr(actions, "context", nullcontext)
    monkeypatch.setattr(actions.bpy.context, "view_layer", SimpleNamespace(objects=SimpleNamespace(active=obj)))
    pushes = []
    monkeypatch.setattr(actions, "push", lambda: pushes.append(obj.location.x))
    bench = SimpleNamespace(full=False, meter=metrics.Meter("agent_script_burst"))
    it = actions.scripts(bench, 10)
    assert next(it) == 0
    assert pushes == list(range(10)) and obj.location.x == 10
    assert len(bench.meter.ops) == 10 and list(it) == []


def test_undo_redo_reacquires_after_each_replacement(monkeypatch):
    current = [SimpleNamespace(name="mesh", location=SimpleNamespace(x=10))]
    monkeypatch.setattr(actions, "target", lambda: current[0])
    monkeypatch.setattr(actions, "binding", lambda op: {"shift": op == "ed.redo"})
    calls = []

    def call(op, key, **kwargs):
        assert op is actions.press and key == "Z"
        calls.append(kwargs["shift"])
        delta = 1 if kwargs["shift"] else -1
        current[0] = SimpleNamespace(name="mesh", location=SimpleNamespace(x=current[0].location.x + delta))
        yield 0
        return {"FINISHED"}

    assert len(list(actions.edit(SimpleNamespace(quick=True, call=call), "undo_redo"))) == 20
    assert calls == [False] * 10 + [True] * 10


def test_one_edit_never_walks_other_objects(monkeypatch):
    obj = SimpleNamespace(name="A", location=SimpleNamespace(x=0))
    monkeypatch.setattr(actions, "target", lambda: obj)
    monkeypatch.setattr(actions, "context", nullcontext)
    monkeypatch.setattr(actions.bpy.context, "view_layer", None)
    monkeypatch.setattr(actions, "push", lambda: None)

    def call(fn, objects, **kwargs):
        assert objects == [obj]
        fn(objects)
        yield 0

    bench = SimpleNamespace(quick=False, call=call, extra={})
    assert len(list(actions.edit(bench, "move_one"))) == 10
    assert bench.extra["objects_per_move"] == 1 and obj.location.x == 10


def test_history_requires_all_steps():
    marks = [dict(category="UNDO", op_idname=op) for op in ["ed.undo"] * 10 + ["ed.redo"] * 10]
    assert driver.matches("undo_redo", marks, "Cube")
    assert not driver.matches("undo_redo", marks[1:], "Cube")
    rows = [dict(source="AGENT", request_id=f"agent_script_burst-{i}", success=True,
                 scene_delta={"modified": ["Cube"]}) for i in range(10)]
    assert driver.matches("agent_script_burst", rows, "Cube")
    assert not driver.matches("agent_script_burst", rows[1:] + rows[-1:], "Cube")
    assert not driver.matches("agent_script_burst", rows, "Other")


def test_delayed_write_must_match_published_size(tmp_path):
    bench = driver.Driver(dict(root=str(tmp_path), mode="stock", scene="", quick=True))
    bench.meter = metrics.Meter("prompt_checkpoint")
    path = tmp_path / "snapshot"
    it = bench.output(path, 3)
    assert next(it) == .05
    path.write_bytes(b"a")
    assert next(it) == .05
    path.write_bytes(b"abc")
    assert next(it) == .2
    assert list(it) == [] and bench.meter.files == {"snapshot": 3}
    assert bench.meter.landed is not None
    with pytest.raises(AssertionError):
        list(bench.output(tmp_path.parent / "unowned"))


def test_boot_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("MIXAR_USER_CONFIG", "/outside")
    monkeypatch.setenv("MIXAR_PER_TAB_UNDO", "0")
    for mode in ("bare", "mixar", "stock"):
        root = tmp_path / mode
        env = runner.profile(root, mode)
        assert "MIXAR_PER_TAB_UNDO" not in env
        assert Path(env["MIXAR_USER_CONFIG"]).is_relative_to(root)
        code = """
import sys, os, importlib.util, pathlib
assert sys.large_scene_mode == os.environ["LARGE_SCENE_MODE"]
assert ("bootstrap" in sys.modules) == (sys.large_scene_mode == "bare")
if sys.large_scene_mode == "mixar":
    p = pathlib.Path("probe.py")
    p.write_text("def register(): raise RuntimeError()")
    spec = importlib.util.spec_from_file_location("mixar.bootstrap.update_checker", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.benchmark_offline
    m.register()
"""
        subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def sample(case, mode, gap=12):
    r = dict.fromkeys(metrics.METRICS, 0)
    r.update(case=case, mode=mode, samples=1, ticks=1, longest_gap_ms=gap, landed_ms=None)
    if case in ("save_copy", "autosave", "recovery_point", "prompt_checkpoint"):
        r.update(landed_ms=12, output_bytes=100)
    return r


def test_complete_matrix_and_compare(tmp_path, monkeypatch):
    fake = tmp_path / "test.blend"
    fake.write_bytes(b"fixture")
    calls = []

    def launch(root, mode, cmd, timeout, gpu=False):
        cases = json.loads((root / "job.json").read_text())["cases"]
        calls.append(root)
        assert ("--enable-event-simulate" in cmd) == ("orbit_solid" in cases)
        assert "--offline-mode" in cmd and "--disable-autoexec" in cmd
        rows = [sample(c, mode, 12 if mode == "stock" else 24) for c in cases]
        (root / "cases.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        (root / "complete").touch()

    monkeypatch.setattr(runner, "launch", launch)
    out = tmp_path / "baseline"
    assert runner.main(["--stock", sys.executable, "--mixar", sys.executable, "--quick", "--repeat", "2",
                        "--scene", str(fake), "--out", str(out)]) == 0
    assert len(calls) == len(set(calls)) == 2 * 3 * len(metrics.GROUPS)
    old = json.loads((out / "results.json").read_text())
    assert len(old["rows"]) == 16 * 3 * 2
    assert old["summary"]["idle"]["mixar"]["vs_stock"]["longest_gap_ms"] == 2
    assert compare.main([str(out), str(out)]) == 0
    new = copy.deepcopy(old)
    new["summary"]["idle"]["mixar"]["frozen_ms"] = 110
    assert compare.compare(old, new, 10, ["frozen_ms"]) == 1
    new["summary"]["idle"]["mixar"]["longest_gap_ms"] = 27
    assert compare.compare(old, new, 13, ["longest_gap_ms"]) == 0
    assert compare.compare(old, new, 12, ["longest_gap_ms"]) == 1
    new["summary"]["idle"]["mixar"]["runs"] = 1
    with pytest.raises(ValueError):
        compare.compare(old, new, 10, ["longest_gap_ms"])


@pytest.mark.parametrize("fault", ["crash", "missing", "timeout", "no_marker"])
def test_never_count_partial_runs(tmp_path, monkeypatch, fault):
    path = tmp_path / "test.blend"
    path.write_bytes(b"fixture")
    out = tmp_path / "results"
    attempts = []

    def broken(root, mode, cmd, timeout, gpu=False):
        attempts.append(mode)
        (root / "cases.jsonl").write_text(json.dumps(sample("idle", mode)))
        if fault == "timeout":
            raise subprocess.TimeoutExpired(cmd, timeout)
        if fault == "crash":
            raise RuntimeError("crash during shutdown")
        if fault == "missing":
            (root / "complete").touch()
            (root / "cases.jsonl").write_text("")

    monkeypatch.setattr(runner, "launch", broken)
    assert runner.main(["--stock", sys.executable, "--scene", str(path),
                        "--out", str(out), "--cases", "idle"]) == 1
    assert attempts == ["stock"]
    report = json.loads((out / "results.json").read_text())
    assert report["failures"] and not report["summary"]
    assert compare.main([str(out), str(out)]) == 2


def test_main_loop_gap_includes_dispatch_and_tail(tmp_path, monkeypatch):
    """A long callback and a later notifier must both land in this case."""
    bench = driver.Driver(dict(root=str(tmp_path), mode="stock", scene="", quick=True))
    now = [0.]
    monkeypatch.setattr(driver.time, "perf_counter", lambda: now[0])
    monkeypatch.setattr(actions, "context", nullcontext)
    monkeypatch.setattr(driver.bpy.ops.wm, "quit_blender", lambda: {"FINISHED"})
    monkeypatch.setattr(driver.bpy.app, "version_string", "5.3.0")
    monkeypatch.setattr(driver.os, "_exit", lambda status: pytest.fail(f"invalid tick {status}"))
    bench.renderer = "test"

    def slow():
        now[0] += .2

    def steps():
        bench.begin("open_file")
        yield from bench.call(slow)
        yield .1
        bench.record()

    bench.stream = steps()
    assert bench.tick() == .01
    now[0] += .01
    assert bench.tick() == .01
    now[0] += .35
    assert bench.tick() is None
    row = json.loads((tmp_path / "cases.jsonl").read_text())
    assert row["sync_ms"] == pytest.approx([200])
    assert row["op_ms"] == pytest.approx([210])
    assert row["longest_gap_ms"] == pytest.approx(350)
    assert row["frozen_ms"] == pytest.approx(560)
    assert (tmp_path / "complete").exists()


def test_checkpoint_refuses_wrong_content(tmp_path, monkeypatch):
    import hashlib
    bench = driver.Driver(dict(root=str(tmp_path), mode="stock", scene="", quick=True))
    path = tmp_path / "test.mixar"
    path.write_bytes(b"checkpoint")
    bench.checkpoint = path, "bad"
    with pytest.raises(AssertionError):
        list(bench.verify_checkpoint())
    bench.checkpoint = path, hashlib.sha256(b"checkpoint").hexdigest()
    bench.expected = ("Scene", 5)
    bench.name = "mesh"
    monkeypatch.setattr(actions, "target", lambda: SimpleNamespace(location=SimpleNamespace(x=3)))
    opened = []
    monkeypatch.setattr(driver, "open_file", lambda path, full: opened.append(path))
    monkeypatch.setattr(driver, "fingerprint", lambda name: ("Scene", 4))
    with pytest.raises(AssertionError, match="contents differ"):
        list(bench.verify_checkpoint())
    assert opened == [path]


def test_recovery_noop_only_for_controls(tmp_path):
    bench = driver.Driver(dict(root=str(tmp_path), mode="stock", scene="", quick=True))
    bench.begin("recovery_point")
    # The control must still cross a timer boundary.
    assert next(bench.write("recovery_point")) == 0
    assert bench.extra["control"] == "no-op"
