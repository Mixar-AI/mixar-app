# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay one workload in a windowed app, checking the restored document before each sample."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys

import bpy

import bench_actions as act
from bench_driver import Driver, fingerprint, open_file
from bench_metrics import ActionLog
from soak_metrics import UNDO_MIB, UNDO_STEPS, sample

AGENT_SCRIPT = """
import bpy
bpy.context.view_layer.objects.active.location.x += 1
for name in ("SoakA", "SoakB"):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
"""


def selected():
    with act.context():
        return sorted(obj.name for obj in bpy.context.selected_objects)


def switch(name):
    from mixar.modules.space_mixie_chat.ui.operators.scene_tab_ops import switch_scene_tab

    with act.context():
        assert switch_scene_tab(bpy.data.scenes[name], was=bpy.context.window.scene)


def allocator():
    """The app's own figures. Growth here is data it still holds, not allocator slack."""
    view = bpy.context.preferences.view
    shown, view.show_statusbar_memory = view.show_statusbar_memory, True
    try:
        text = act.view()[0].screen.statusbar_info()
    finally:
        view.show_statusbar_memory = shown
    return dict(allocator=text.rsplit("Memory: ", 1)[-1].split(" | ")[0],
                undo=bpy.app.memory_usage_undo())


def collect(path, row, flush):
    # No RNA or UI access on this thread. The history writer runs on its own FIFO.
    flush()
    row.update(sample())
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, allow_nan=False) + "\n")


class SoakDriver(Driver):
    def setup(self, case):
        yield from self.ready()
        settings = bpy.context.preferences.edit
        settings.use_global_undo = True
        settings.undo_steps = UNDO_STEPS
        settings.undo_memory_limit = UNDO_MIB
        open_file(self.scene, self.full)
        yield .8
        self.original = act.view()[0].scene.name
        # Reopening must restore the file's own saved active object and selection.
        self.name = act.target().name if case == "open_file" else act.prepare()
        assert len(bpy.data.objects) == self.job["objects"]
        if case == "scene_tabs":
            from mixar.modules.space_mixie_chat.ui.operators.scene_tab_ops import new_scene_tab

            with act.context():
                self.other = new_scene_tab("Soak").name
            yield .15
            assert act.view()[0].scene.name == self.other
            switch(self.original)
            yield .15
        elif case == "duplicate_delete":
            with act.context():
                batch = act.moving_objects(True, self.name)[:128]
                for obj in batch:
                    obj.select_set(True)
                self.batch = len(batch)
        elif case == "select_toggle":
            with act.context():
                act.done(bpy.ops.object.select_all(action='DESELECT'))
        elif case == "orbit_solid":
            with act.context():
                act.done(bpy.ops.view3d.view_all(center=False))
            yield .5
            yield from act.mouse_setup(case, False)
        if case in ("undo_redo", "duplicate_delete"):
            with act.context():
                act.push()
        self.x = act.target().location.x
        self.expected = fingerprint(self.name)
        self.meshes = len(bpy.data.meshes)
        self.selection = selected()
        if case == "duplicate_delete":
            assert len(self.selection) == self.batch
        yield from self.settle()

    def settle(self):
        from mixar.modules.operation_history.core import capture_service
        from mixar.modules.session_recovery import snapshots

        def idle():
            return (not snapshots._queue and not bpy.app.timers.is_registered(capture_service._drain)
                    and bpy.context.window_manager.mixar_snapshot_ready())

        # Allow notifiers to enqueue work, wait for the history debounce and publication,
        # then fence maintenance submitted by snapshot completion on its single worker.
        yield .15
        yield from self.wait(idle, "history and snapshots", 12)
        fence = snapshots._pool.submit(lambda: None)
        yield from self.wait(fence.done, "snapshot maintenance", 12)
        fence.result()
        yield from self.wait(idle, "idle document", 12)

    def operator(self, fn, *args, **kwargs):
        act.done((yield from self.call(fn, *args, override=True, **kwargs)))

    def undo_redo(self):
        yield from self.call(act.move, [act.target()], override=True)
        act.moved(self.name, self.x + 1)
        for op, delta in ((bpy.ops.ed.undo, 0), (bpy.ops.ed.redo, 1), (bpy.ops.ed.undo, 0)):
            yield from self.operator(op)
            act.moved(self.name, self.x + delta)

    def duplicate_delete(self):
        count = len(bpy.data.objects)
        yield from self.operator(bpy.ops.object.duplicate, 'EXEC_DEFAULT', True)
        copies = selected()
        assert len(copies) == self.batch and not set(copies).intersection(self.selection)
        assert len(bpy.data.objects) == count + self.batch
        yield from self.operator(bpy.ops.object.delete, 'EXEC_DEFAULT', True)
        assert len(bpy.data.objects) == count and all(n not in bpy.data.objects for n in copies)
        yield from self.operator(bpy.ops.ed.undo)
        assert len(bpy.data.objects) == count + self.batch and selected() == copies
        yield from self.operator(bpy.ops.ed.undo)
        assert all(n not in bpy.data.objects for n in copies)

    def orbit(self):
        space = act.view()[1].spaces.active
        view = space.region_3d
        assert space.shading.type == 'SOLID'
        rotation, location = view.view_rotation.copy(), view.view_location.copy()
        distance, perspective = view.view_distance, view.view_perspective
        act.event('MOUSEMOVE', 'NOTHING')
        yield 0
        yield from act.inputs(self, True)
        view.view_perspective = perspective
        view.view_rotation, view.view_location, view.view_distance = rotation, location, distance
        act.view()[1].tag_redraw()
        yield 0
        assert view.view_perspective == perspective and abs(view.view_rotation.dot(rotation)) > .99999
        assert (view.view_location - location).length < .0001 and view.view_distance == distance

    def perform(self, case):
        if case == "undo_redo":
            yield from self.undo_redo()
        elif case == "duplicate_delete":
            yield from self.duplicate_delete()
        elif case == "select_toggle":
            yield from self.operator(bpy.ops.object.select_all, 'EXEC_DEFAULT', True, action='SELECT')
            assert len(selected()) == self.job["objects"]
            yield from self.operator(bpy.ops.object.select_all, 'EXEC_DEFAULT', True, action='DESELECT')
            assert not selected()
        elif case == "orbit_solid":
            yield from self.orbit()
        elif case in ("autosave", "prompt_checkpoint"):
            yield from self.write(case)
            assert self.meter.landed is not None and self.meter.files
            if case == "autosave":
                # The next write must publish a new file at the same PID-specific path.
                path, = self.meter.files
                (self.root / path).unlink()
        elif case == "agent_script_single":
            yield from act.scripts(self, 1, AGENT_SCRIPT)
            assert all(n in act.view()[0].scene.objects for n in ("SoakA", "SoakB"))
            # The executor pushed the pre-script checkpoint. Close the edit before undo.
            with act.context():
                act.push()
            yield from self.operator(bpy.ops.ed.undo)
            assert all(n not in bpy.data.objects for n in ("SoakA", "SoakB"))
        elif case == "open_file":
            # A no-op open cannot restore this unsaved change.
            act.target().location.x += 1
            act.moved(self.name, self.x + 1)
            yield from self.call(open_file, self.scene, self.full)
            yield .35
        elif case == "scene_tabs":
            for name in (self.other, self.original):
                yield from self.call(switch, name)
                yield .12
                assert act.view()[0].scene.name == name
        else:
            raise ValueError(case)

    def sequence(self):
        # run_case.py puts large_scene on sys.path. The Windows sampler also
        # shares the QA directory's PROCESS_MEMORY_COUNTERS_EX implementation.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        case, = self.job["cases"]
        yield from self.setup(case)
        from mixar.modules.operation_history.core import store

        with ThreadPoolExecutor(1, thread_name_prefix="soak") as worker:
            for index in range(1, self.job["soak"] + 1):
                print(case, index, flush=True)
                self.meter = ActionLog(case)
                yield from self.perform(case)
                yield from self.settle()
                assert Path(bpy.data.filepath).resolve() == self.scene
                assert act.view()[0].scene.name == self.original
                assert len(act.view()[0].scene.objects) == self.job["objects"]
                assert len(bpy.data.meshes) == self.meshes
                assert fingerprint(self.name) == self.expected and selected() == self.selection
                act.moved(self.name, self.x)
                edit = bpy.context.preferences.edit
                assert edit.use_global_undo
                assert (edit.undo_steps, edit.undo_memory_limit) == (UNDO_STEPS, UNDO_MIB)
                row = dict(round=index, pid=os.getpid(), files=self.meter.files, landed_ms=self.meter.landed,
                           **allocator())
                self.meter = None
                future = worker.submit(collect, self.root / "samples.jsonl", row, store.flush)
                yield from self.wait(future.done, "resource sample", 10)
                future.result()
