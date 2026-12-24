# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One persistent 10 ms heartbeat, one generator transition at most per tick."""
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import traceback

import bpy

import bench_actions as act
from bench_metrics import GROUPS, Meter


def check_mode(mode):
    assert sys.large_scene_mode == mode, "isolated startup hook missing"
    assert bpy.app.version[:2] == (5, 3) and not bpy.app.background, bpy.app.version
    native = hasattr(bpy.context.window_manager, "mixar_undo_push")
    assert native == (mode != "stock"), f"wrong executable for {mode}"
    if mode == "mixar":
        assert sys.modules["mixar.bootstrap.update_checker"].benchmark_offline
    else:
        assert "mixar.bootstrap.operation_log_module" not in sys.modules
        assert "mixar" not in sys.modules, "Mixar Python active in baseline"
        if mode == "bare":
            assert sys.modules["bootstrap"].benchmark_stub


def open_file(path, full):
    if full:
        from mixar.modules.agent_bubble.core.bubble_windows import prepare_file_read_window
        window = prepare_file_read_window()
    else:
        window = act.view()[0]
    # Never carry area/region overrides through Main replacement.
    with bpy.context.temp_override(window=window):
        act.done(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False))
    assert Path(bpy.data.filepath).resolve() == path.resolve(), bpy.data.filepath


def history():
    from mixar.modules.operation_history.core import scene_key, store
    sid = scene_key.get_scene_history_id(act.view()[0].scene)
    assert sid and sid != "_nosession"
    return sid, store.read_operations(sid, limit=0)


def matches(case, rows, name):
    if case == "undo_redo":
        return [r["op_idname"] for r in rows if r["category"] == "UNDO"] == (
            ["ed.undo"] * 10 + ["ed.redo"] * 10)
    if case.startswith("agent_script"):
        n = 1 if case.endswith("single") else 10
        return {r["request_id"] for r in rows if r["source"] == "AGENT" and r["success"]
                and name in r["scene_delta"]["modified"]} == {f"{case}-{i}" for i in range(n)}
    return any(r["source"] == "USER" and name in r["scene_delta"].get("modified", []) for r in rows)


def fingerprint(name):
    obj = bpy.data.objects[name]
    return (tuple(sorted(s.name for s in bpy.data.scenes)), len(bpy.data.objects),
            len(bpy.data.materials), len(obj.data.polygons), tuple(obj.location),
            sorted((im.name, im.packed_file.size) for im in bpy.data.images
                   if im.packed_file and im.users))  # A normal save drops unused images.


class Driver:
    def __init__(self, job):
        self.job = job
        self.root = Path(job["root"])
        self.scene = Path(job["scene"])
        self.full = job["mode"] == "mixar"
        self.quick = job["quick"]
        self.stream = self.sequence()
        self.due = 0
        self.meter = None
        self.checkpoint = None
        self.busy = False
        self.iteration = lambda: None
        if job["mode"] != "stock":
            try:
                import aud
            except ImportError:
                pass
            else:
                self.iteration = getattr(aud, "_mixar_main_loop_iteration", self.iteration)

    def tick(self):
        if self.busy:
            return .01
        self.busy = True
        try:
            now = time.perf_counter()
            if self.meter:
                self.meter.tick(now)
            if now >= self.due:
                delay = next(self.stream, None)
                if delay is None:
                    (self.root / "complete").write_text("ok", encoding="utf-8")
                    with act.context():
                        act.done(bpy.ops.wm.quit_blender())
                    return None
                self.due = time.perf_counter() + delay
            return .01
        except BaseException:
            traceback.print_exc()
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(2)
        finally:
            self.busy = False

    def call(self, fn, *args, override=False, **kwargs):
        start = time.perf_counter()
        with act.context() if override else nullcontext():
            result = fn(*args, **kwargs)
        self.meter.sync.append(1000 * (time.perf_counter() - start))
        yield 0
        self.meter.ops.append(1000 * (self.meter.last - start))
        return result

    def begin(self, case):
        self.extra = {"first_iteration": self.iteration()}
        self.meter = Meter(case)

    def record(self):
        row = self.meter.finish()
        self.meter = None
        row.update(self.extra)
        row["end_iteration"] = self.iteration()
        row["renderer"] = self.renderer
        row["mode"] = self.job["mode"]
        row["version"] = bpy.app.version_string
        row["objects"] = len(bpy.data.objects)
        print("PASS", row["case"], row["longest_gap_ms"], flush=True)
        with (self.root / "cases.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, allow_nan=False) + "\n")

    def wait(self, check, description, timeout=120):
        until = time.perf_counter() + timeout
        while not (value := check()):
            if time.perf_counter() > until:
                raise AssertionError("timed out waiting for " + description)
            yield .05
        return value

    def output(self, path, size=None):
        path = Path(path)
        assert path.resolve().is_relative_to(self.root), f"write outside profile: {path}"
        def published():
            return path.is_file() and path.stat().st_size > 0 and (
                size is None or path.stat().st_size == size)
        yield from self.wait(published, str(path))
        landed = time.perf_counter()
        count = path.stat().st_size
        yield .2
        assert published() and path.stat().st_size == count, f"unstable write: {path}"
        self.meter.landed = (landed - self.meter.start) * 1000
        self.meter.files[str(path.relative_to(self.root))] = count

    def write(self, case):
        if case == "save_copy":
            path = self.root / "copy.blend"
            kwargs = {} if self.job["mode"] == "stock" else {"file_extension": "BLEND"}
            done = yield from self.call(bpy.ops.wm.save_as_mainfile, filepath=str(path),
                                        copy=True, compress=False, override=True, **kwargs)
            act.done(done)
            yield from self.output(path)
        elif case == "autosave":
            ext = "blend" if self.job["mode"] == "stock" else "mixar"
            path = Path(bpy.app.tempdir).parent / f"{self.scene.stem}_{os.getpid()}_autosave.{ext}"
            assert not path.exists(), "stale autosave"
            act.done((yield from self.call(bpy.ops.wm.save_auto_save, override=True)))
            yield from self.output(path)
        elif not self.full:
            self.extra["control"] = "no-op"
            yield from self.call(lambda: None)
        elif case == "recovery_point":
            from mixar.modules.session_recovery import journal, runtime
            jr = runtime._state["journal"]
            previous = jr.seq
            yield from self.call(runtime.write_save_point, ["benchmark"])
            def point():
                data = journal.read_manifest(jr.dir) or {}
                return next((p for p in data.get("save_points", [])
                             if p["seq"] > previous and p["reason"] == "benchmark"), None)
            record = yield from self.wait(point, "new recovery manifest entry")
            yield from self.output(record["file"], record["bytes"])
        elif case == "prompt_checkpoint":
            from mixar.modules.space_mixie_chat.core import turn_checkpoints as turns
            record = yield from self.call(turns.capture, act.view()[0].scene, "Benchmark",
                                          session_id="bench", override=True)
            assert record, "checkpoint capture refused"
            def published():
                return turns.get_checkpoint("bench", record["id"])
            row = yield from self.wait(published, "indexed checkpoint")
            assert row["kind"] == "turn" and Path(row["original_path"]).resolve() == self.scene
            path = Path(turns._file_path(row))
            yield from self.output(path, row["bytes"])
            self.checkpoint = (path, row["sha256"])
        else:
            raise ValueError(case)
        assert Path(bpy.data.filepath).resolve() == self.scene

    def verify_checkpoint(self):
        path, digest = self.checkpoint
        # Deliberately outside all timed windows, after the final case of this group.
        with path.open("rb") as f:
            assert hashlib.file_digest(f, "sha256").hexdigest() == digest
        act.target().location.x += 9
        open_file(path, self.full)
        yield .2
        assert fingerprint(self.name) == self.expected, "checkpoint contents differ"
        print("Checkpoint reopened and verified", flush=True)

    def ready(self):
        if self.full:
            yield from self.wait(lambda: sys.modules["bootstrap"]._ui_loading_complete,
                                 "Mixar UI registration", 60)
            assert sys.modules["mixar.modules.space_mixie_chat.ui.operators.auth_ops"].benchmark_offline
            from mixar.modules.session_recovery import runtime
            from mixar.modules.space_mixie_chat.core import turn_checkpoints as turns
            assert runtime._state["journal"] and Path(runtime.recovery_root()).resolve().is_relative_to(self.root)
            assert Path(turns.checkpoints_root()).resolve().is_relative_to(self.root)
        yield .4 if self.quick else 2
        import gpu
        self.renderer = gpu.platform.renderer_get()
        print("Renderer", self.renderer, flush=True)

    def sequence(self):
        cases = self.job["cases"]
        yield from self.ready()
        if "open_file" in cases:
            self.begin("open_file")
            yield from self.call(open_file, self.scene, self.full)
            yield 1.4 if self.quick else 4
            assert len(bpy.data.objects) and act.view()
            self.record()
        else:
            open_file(self.scene, self.full)
            yield .8 if self.quick else 4
        if "idle" in cases:
            self.begin("idle")
            yield 2 if self.quick else 10
            self.record()
        if all(c in ("open_file", "idle") for c in cases):
            return
        self.name = act.prepare()
        if "mouse_move" in cases or "orbit_solid" in cases:
            with act.context():
                act.done(bpy.ops.view3d.view_all(center=False))
            yield .5
        if any(c in cases for c in ("save_copy", "autosave", "recovery_point", "prompt_checkpoint")):
            # Reopening a stale copy of the input must fail the checkpoint check.
            with act.context():
                act.move([act.target()])
        yield .3
        for case in cases:
            if case in ("open_file", "idle"):
                continue
            print("START", case, flush=True)
            if case in ("undo_redo", "select_toggle"):
                act.event('MOUSEMOVE', 'NOTHING')
                yield .1
            check = self.full and case in ("move_one", "move_many", "idle_after_edit", "undo_redo",
                                           "agent_script_single", "agent_script_burst")
            if case == "undo_redo":
                with act.context():
                    act.push()
                for _ in range(10):
                    with act.context():
                        act.move([act.target()])
                    yield 0
                yield .3 if self.quick else 1.5
            if case in ("orbit_solid", "mouse_move"):
                yield from act.mouse_setup(case, self.job["rendered"])
            if case == "prompt_checkpoint" and self.full:
                self.expected = fingerprint(self.name)
            if check:
                sid, rows = history()
                last = max((r["seq"] for r in rows), default=0)
            if case == "idle_after_edit":
                x = act.target().location.x
                with act.context():
                    act.move([act.target()])
                act.moved(self.name, x + 1)
            self.begin(case)
            if case == "idle_after_edit":
                yield 3 if self.quick else 10
            elif case in ("orbit_solid", "mouse_move"):
                yield from act.inputs(self, case == "orbit_solid")
            elif case.startswith("agent_script"):
                yield from act.scripts(self, 1 if case.endswith("single") else 10)
            elif case in ("save_copy", "autosave", "recovery_point", "prompt_checkpoint"):
                yield from self.write(case)
            else:
                yield from act.edit(self, case)
            if case != "idle_after_edit":
                yield .35 if self.quick else 3
            if check:
                def recorded():
                    current, rows = history()
                    assert current == sid, "history split across scene IDs"
                    fresh = [r for r in rows if r["seq"] > last]
                    self.extra["history_rows"] = len(fresh)
                    return matches(case, fresh, self.name)
                yield from self.wait(recorded, case + " history rows", 10)
            self.record()
            yield 0
        if self.checkpoint:
            yield from self.verify_checkpoint()


def start(job):
    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    check_mode(job["mode"])
    assert bpy.app.use_event_simulate == any(c in GROUPS["input"] for c in job["cases"])
    bpy.app.use_userpref_skip_save_on_exit = True
    prefs = bpy.context.preferences
    prefs.view.show_splash = False
    prefs.view.use_save_prompt = False
    prefs.filepaths.use_auto_save_temporary_files = False
    prefs.filepaths.temporary_directory = job["tmp"]
    assert Path(bpy.app.tempdir).resolve().is_relative_to(Path(job["tmp"])), bpy.app.tempdir
    if "soak" in job:
        from soak_driver import SoakDriver
        driver = SoakDriver(job)
    else:
        driver = Driver(job)
    bpy.app.timers.register(driver.tick, first_interval=.1, persistent=True)
