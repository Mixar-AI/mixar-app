# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Real-app task-context isolation diagnostic. GIL remains ON throughout.

Ten Python threads interleave controlled context reads. This is NOT proof of
parallel bpy execution, arbitrary script safety, or a complete read-only policy.
"""

from concurrent.futures import ThreadPoolExecutor
import gc
import json
import os
from pathlib import Path
import sys
import threading

import _bpy
import bpy


def rejects(exception, callback):
    try:
        callback()
    except exception:
        return
    raise AssertionError(f"Expected {exception.__name__}")


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled(), "This diagnostic requires the interim GIL gate"
    context = bpy.context
    scene = context.scene
    main_active = context.active_object
    main_selection = tuple(context.selected_objects)
    objects = []
    for index in range(10):
        obj = bpy.data.objects.new(f"TaskContextProbe{index}", None)
        scene.collection.objects.link(obj)
        objects.append(obj)
    scopes = [_bpy._mixar_task_context(scene, obj, [obj]) for obj in objects]
    nested = [_bpy._mixar_task_context(scene, objects[(i + 1) % 10], [])
              for i in range(10)]
    barrier = threading.Barrier(10, timeout=30)
    cached_override = context.temp_override
    cached_manager = context.temp_override()

    def worker(index):
        scope = scopes[index]
        with scope as address:
            barrier.wait()
            for _ in range(100):
                assert bpy.context is context
                assert context.scene == scene
                assert context.object == context.active_object == objects[index]
                assert context.selected_objects == [objects[index]]
                assert context.selected_editable_objects == [objects[index]]
                assert context.window is None and context.area is None
                assert context.region is None and context.screen is None
                assert context.workspace is None
            rejects(RuntimeError, lambda: context.temp_override)
            rejects(RuntimeError, cached_override)
            rejects(RuntimeError, cached_manager.__enter__)
            rejects(AttributeError, lambda: setattr(objects[index], "location", (9, 9, 9)))
            rejects(RuntimeError, scope.__enter__)
            try:
                with nested[index] as nested_address:
                    assert nested_address != address
                    assert context.active_object == objects[(index + 1) % 10]
                    assert context.selected_objects == []
                    rejects(RuntimeError, lambda: scope.__exit__(None, None, None))
                    raise ValueError("exercise exception cleanup")
            except ValueError:
                pass
            assert context.active_object == objects[index]
            assert context.selected_objects == [objects[index]]
            barrier.wait()
        rejects(RuntimeError, scope.__enter__)
        return {"context_address": address, "thread_id": threading.get_native_id(),
                "object": objects[index].name, "pid": os.getpid()}

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(worker, range(10)))
    assert len({item["context_address"] for item in results}) == 10
    assert len({item["thread_id"] for item in results}) == 10
    assert {item["pid"] for item in results} == {os.getpid()}
    assert bpy.context is context and context.scene == scene
    assert context.active_object == main_active
    assert tuple(context.selected_objects) == main_selection
    objects[0].location.x = 2  # Worker write guards must not leak onto the main thread.
    assert objects[0].location.x == 2
    with cached_manager:
        assert context.scene == scene

    # A scope prepared for a subsequently deleted scene must reject entry.
    removed_scene = bpy.data.scenes.new("TaskContextExpired")
    expired = _bpy._mixar_task_context(removed_scene, None, [])
    bpy.data.scenes.remove(removed_scene)
    rejects(ReferenceError, expired.__enter__)
    rejects(ReferenceError, lambda: _bpy._mixar_task_context(removed_scene, None, []))

    # A live task must also detect owner invalidation on its next facade read.
    removable = bpy.data.scenes.new("TaskContextActiveExpiry")
    live_scope = _bpy._mixar_task_context(removable, None, [])
    ready, resume = threading.Event(), threading.Event()

    def expiring_worker():
        with live_scope:
            assert context.scene == removable
            ready.set()
            assert resume.wait(30)
            rejects(ReferenceError, lambda: context.scene)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(expiring_worker)
        assert ready.wait(30)
        bpy.data.scenes.remove(removable)
        resume.set()
        future.result(timeout=30)

    # Thread-state cleanup must dispose of scopes abandoned without __exit__.
    abandoned = _bpy._mixar_task_context(scene, objects[0], [])
    thread = threading.Thread(target=abandoned.__enter__)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive()
    del abandoned, expired, live_scope, scopes, nested
    gc.collect()
    assert context.scene == scene
    assert sys._is_gil_enabled()
    result = {"scope": "task_context_isolation_not_parallel_bpy", "gil_enabled": True,
              "workers": results, "reads_per_worker": 100, "scene": scene.name,
              "main_context_preserved": True, "nested_exception_cleanup": True,
              "expired_owner_rejected": True, "cached_override_rejected": True}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_TASK_CONTEXT_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
