# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Real-Main native retirement diagnostic; workers do not execute bpy scripts."""

import json
from pathlib import Path
import sys

import _bpy
import bpy


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    objects = []
    for index in range(10):
        obj = bpy.data.objects.new(f"__mixar_lifetime_probe_{index}", None)
        bpy.context.scene.collection.objects.link(obj)
        objects.append(obj)
    names = [obj.name for obj in objects]
    assert all(obj.name in bpy.context.scene.objects for obj in objects)
    result = _bpy._mixar_task_lifetime_probe(objects)
    assert result["workers"] == result["pins_before_delete"] == result["deleted"] == 10
    assert result["stale_native_handles_rejected"] == 10
    assert all(name not in bpy.data.objects for name in names)
    rejected = 0
    for obj in objects:
        try:
            obj.name
        except ReferenceError:
            rejected += 1
        else:
            raise AssertionError("Deleted object wrapper remained valid")
    result["invalidated_wrappers"] = rejected
    result["gil_enabled"] = getattr(sys, "_is_gil_enabled", lambda: True)()
    assert result["gil_enabled"], "Intermediate startup gate was bypassed"
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_NATIVE_LIFETIME_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
