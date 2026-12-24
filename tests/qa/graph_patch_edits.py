# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Owner edits shared by the random and mixed viewport fixtures."""

from typing import NamedTuple
import random
import sys
import time


PAIRS = (("object_hide", "object_show"), ("parent_clear", "parent_set"),
         ("bevel_add", "bevel_remove"), ("assign", "restore"),
         ("collection_hide", "collection_show"), ("empty_add", "empty_remove"))
EDITS = {key for pair in PAIRS for key in pair} | {"repeat", "combined", "reverse", "mute", "unmute"}


def schedule(seed):
    rng = random.Random(seed)
    pairs = list(PAIRS)
    rng.shuffle(pairs)
    singles = [key for pair in pairs for key in pair]
    singles.insert(rng.randrange(len(singles) + 1), "repeat")
    i = singles.index("bevel_add") + 1
    singles[i:i] = ["mute", "unmute"]
    order = list(PAIRS)
    rng.shuffle(order)
    return ([(key, [key]) for key in singles] +
            [("combined", [a for a, _ in order] + ["repeat"]),
             ("reverse", [b for _, b in reversed(order)])])


def validate(hits, seen, noops, refused, timings, mode, artist, background):
    expected = {"edit_" + key for key in EDITS}
    assert expected <= hits and not expected & refused, (expected - hits, expected & refused)
    assert "edit_repeat" in noops, "Repeated tag rebuilt owners"
    assert timings["visibility_local"], "No incremental visibility pass observed"
    if mode == "verify":
        for prefix in ("undo_", "redo_"):
            required = {prefix + key for key in EDITS}
            assert required <= seen, required - seen
    if artist and mode == "trace":
        slow = {k: max(timings["native_" + k]) for k in expected
                if max(timings["native_" + k]) >= 100}
        assert not slow, slow
        if not background:
            return
        for key in ("assign", "restore", "bevel_add", "bevel_remove", "object_hide", "object_show"):
            samples = timings["wall_edit_" + key]
            assert samples and max(samples) < 120, (key, samples)


class OwnerState(NamedTuple):
    hidden: bool
    parent: str | None
    bevel: bool
    material: str
    collection_hidden: bool
    empty: bool
    revision: int
    bevel_visible: bool | None


def check_evaluated(obj, current):
    assert (obj.parent.original.name if obj.parent else None) == current.parent
    assert ("Local Bevel" in obj.modifiers) == current.bevel
    assert obj.data.materials[0].original.name == current.material
    if current.bevel:
        assert obj.modifiers["Local Bevel"].show_viewport == current.bevel_visible


def replay(bpy, opt, subject=None, batch=None, evict=None):
    if opt.baseline:
        return
    ctx, ops, data = bpy.context, bpy.ops, bpy.data
    if subject is None:
        # A linked mesh and a child force the shared-data and transform closures.
        batch = data.collections.new("Owner Batch")
        ctx.scene.collection.children.link(batch)
        mesh = data.meshes.new("Owner Mesh")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        mesh.materials.append(data.materials.new("Owner Finish"))
        subject = data.objects.new("Owner", mesh)
        ctx.scene.collection.objects.link(subject)
        parent = data.objects.new("Owner Parent", None)
        ctx.scene.collection.objects.link(parent)
        subject.parent = parent
        child = data.objects.new("Owner Child", mesh)
        ctx.scene.collection.objects.link(child)
        child.parent = subject
        for i in range(max(1, min(250, opt.objects // 6))):
            batch.objects.link(data.objects.new("Batch", mesh.copy()))
    name, group = subject.name, batch.name
    original = subject.data.materials[0].name
    alternate = (next(m.name for m in data.materials if m.name.startswith("Finish") and m.name != original)
                 if opt.artist else "Graph Surface")
    parent_name = subject.parent.name
    member = batch.objects[0].name
    extra = "Owner Empty Collection"
    assert extra not in data.collections
    ctx.view_layer.update()

    def state():
        data = bpy.data
        obj = data.objects[name]
        bevel = obj.modifiers.get("Local Bevel")
        return OwnerState(
            hidden=obj.hide_viewport, parent=obj.parent.name if obj.parent else None,
            bevel=bevel is not None, material=obj.data.materials[0].name,
            collection_hidden=data.collections[group].hide_viewport, empty=extra in data.collections,
            revision=obj.get("patch_revision", 0),
            bevel_visible=bevel.show_viewport if bevel is not None else None,
        )

    def mutate(keys):
        data = bpy.data
        obj = data.objects[name]
        for key in keys:
            if key.startswith("object_"):
                obj.hide_viewport = key == "object_hide"
            elif key.startswith("parent_"):
                obj.parent = None if key == "parent_clear" else data.objects[parent_name]
            elif key == "bevel_add":
                obj.modifiers.new("Local Bevel", "BEVEL")
            elif key in {"mute", "unmute"}:
                obj.modifiers["Local Bevel"].show_viewport = key == "unmute"
                # Request a relations refresh even if this RNA setter only tags geometry.
                obj.hide_viewport = not obj.hide_viewport
                obj.hide_viewport = not obj.hide_viewport
            elif key == "bevel_remove":
                obj.modifiers.remove(obj.modifiers["Local Bevel"])
            elif key in {"assign", "restore"}:
                obj.data.materials[0] = data.materials[alternate if key == "assign" else original]
            elif key.startswith("collection_"):
                data.collections[group].hide_viewport = key == "collection_hide"
            elif key == "empty_add":
                ctx.scene.collection.children.link(data.collections.new(extra))
            elif key == "empty_remove":
                data.collections.remove(data.collections[extra])
            elif key == "repeat":
                # Tag twice but leave identical topology. Give undo a scalar to restore.
                obj.hide_viewport = not obj.hide_viewport
                obj.hide_viewport = not obj.hide_viewport
                obj["patch_revision"] = obj.get("patch_revision", 0) + 1
                obj.update_tag()
            else:
                raise AssertionError(key)

    def measure(label, fn):
        if evict is not None:
            evict[::64] = bytes([len(label)]) * (len(evict) // 64)
        print("PATCH_CASE", label, file=sys.stderr, flush=True)
        start = time.perf_counter()
        fn()
        ctx.view_layer.update()
        print("PATCH_TIME", label, (time.perf_counter() - start) * 1000, file=sys.stderr, flush=True)
        dg = ctx.evaluated_depsgraph_get()
        current = state()
        assert (name in dg.view_layer_eval.objects) == (not current.hidden)
        assert (member in dg.view_layer_eval.objects) == (not current.collection_hidden)
        if not current.hidden:
            check_evaluated(bpy.data.objects[name].evaluated_get(dg), current)
        return current

    def push(label):
        assert ops.ed.undo_push(message=label) == {"FINISHED"}

    def history(op):
        assert op.poll() and op() == {"FINISHED"}

    assert ops.ed.undo_push.poll()
    push("Before owner edits")
    for key, keys in schedule(opt.seed):
        before = state()
        after = measure("edit_" + key, lambda: mutate(keys))
        assert before != after
        if key in {"mute", "unmute"}:
            assert after.bevel_visible == (key == "unmute")
        push("Owner " + key)
        assert measure("undo_" + key, lambda: history(ops.ed.undo)) == before
        assert measure("redo_" + key, lambda: history(ops.ed.redo)) == after
