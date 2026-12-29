# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Small multi-scene editor replay. Preserve the original random draw order."""

from collections import Counter
import random
import sys
import traceback


def validate(lines, steps, mode):
    updates = [line for line in lines if line.startswith("MIXAR_DEG result=")]
    failures = [line for line in lines if "mismatch" in line or "result=invalid" in line
                or line.startswith("PATCH_ERROR")]
    assert not failures, failures[:5]
    completed = [int(line.split()[1]) for line in lines if line.startswith("PATCH_STEP ")]
    assert completed == list(range(1, steps + 1))
    assert any(line.startswith("PATCH_DONE ") for line in lines)
    reasons = Counter(line.split("reason=")[1].split()[0] for line in updates)
    print("editor relations", dict(reasons))
    if steps >= 100:
        if mode == "verify":
            assert any(line.startswith("MIXAR_DEG_EVAL ") and "result=ok" in line for line in lines)
        assert reasons["forced" if mode == "full" else "ok"]


def replay(bpy, opt):
    ctx, ops = bpy.context, bpy.ops
    rng = random.Random(opt.seed)
    counts = Counter()
    step = 0
    ctx.preferences.view.show_splash = False

    def window():
        return bpy.context.window_manager.windows[0]

    def objects():
        return list(window().view_layer.objects)

    def op(fn, **kwargs):
        win = window()
        areas = [a for a in win.screen.areas if a.type == "VIEW_3D"]
        override = dict(window=win, screen=win.screen)
        if areas:
            area = max(areas, key=lambda a: a.width * a.height)
            override.update(area=area, region=next(r for r in area.regions if r.type == "WINDOW"))
        with ctx.temp_override(**override):
            return fn(**kwargs) if fn.poll() else None

    def select():
        layer = window().view_layer
        for obj in layer.objects:
            if obj.select_get():
                obj.select_set(False)
        obj = rng.choice(objects())
        obj.select_set(True)
        layer.objects.active = obj

    def many():
        sample = rng.sample(objects(), min(len(objects()), rng.choice((3, 40, 400))))
        for obj in sample:
            obj.select_set(rng.random() < .6)

    def add():
        data = bpy.data
        obj = data.objects.new("N%04d" % rng.randrange(9999), rng.choice(list(data.meshes) or [None]))
        root = window().scene.collection
        rng.choice([root, *root.children]).objects.link(obj)

    def delete():
        if len(bpy.data.objects) > 4:
            bpy.data.objects.remove(rng.choice(objects()), do_unlink=True)

    actions = {
        "sel1": select, "many": many, "add": add, "dele": delete,
        "coll": lambda: window().scene.collection.children.link(bpy.data.collections.new("C")),
        "hide": lambda: rng.choice(objects()).hide_set(rng.random() < .7),
        "scene": lambda: setattr(window(), "scene", rng.choice(list(bpy.data.scenes))),
        "ren": lambda: setattr(rng.choice(objects()), "name", "R%d" % rng.randrange(99999)),
        "par": lambda: setattr(rng.choice(objects()), "parent", None),
        "act": lambda: setattr(window().view_layer.objects, "active", rng.choice(objects())),
        "undo": lambda: op(ops.ed.undo), "redo": lambda: op(ops.ed.redo),
        "push": lambda: op(ops.ed.undo_push, message="x"),
        "allsel": lambda: op(ops.object.select_all, action=rng.choice(("SELECT", "DESELECT", "INVERT"))),
        "dup": lambda: len(objects()) < 40 and op(ops.object.duplicate),
        "odel": lambda: len(objects()) > 2 and op(ops.object.delete),
        "rnd": lambda: op(ops.object.select_random, ratio=.2, seed=rng.randrange(99)),
    }

    def tick():
        nonlocal step
        if step == opt.steps:
            print("PATCH_DONE", opt.seed, dict(counts), file=sys.stderr, flush=True)
            if opt.gui:
                ops.wm.quit_blender()
            return None
        step += 1
        key = "sel1" if rng.random() < .35 else rng.choice(list(actions))
        print("PATCH_STEP", step, key, window().scene.name, len(objects()), file=sys.stderr, flush=True)
        if not objects() and key in {"sel1", "dele", "hide", "ren", "par", "act"}:
            counts["empty_skip"] += 1
        else:
            actions[key]()
            counts[key] += 1
        if not opt.gui:
            window().view_layer.update()
        return 0.0

    def setup():
        data = bpy.data
        mesh = data.meshes.new("m")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        for index, scene in enumerate((window().scene, data.scenes.new("S2"))):
            for group in range(2):
                collection = data.collections.new("G%d%d" % (index, group))
                scene.collection.children.link(collection)
                for i in range(group, opt.objects, 2):
                    obj = data.objects.new("P%d_%d_%d" % (index, group, i // 2), mesh)
                    obj.location = (group, (i // 2) * .1, 0)
                    collection.objects.link(obj)
        window().view_layer.update()
        assert op(ops.ed.undo_push, message="setup") == {"FINISHED"}
        if opt.gui:
            bpy.app.timers.register(guard(tick), first_interval=.1, persistent=True)
        else:
            while tick() is not None:
                pass

    def guard(fn):
        def wrapped():
            try:
                return fn()
            except Exception:
                traceback.print_exc()
                print("PATCH_ERROR editor", step, file=sys.stderr, flush=True)
                ops.wm.quit_blender()
        return wrapped

    def layout():
        win = window()
        extra = [a for a in win.screen.areas if a.type not in {"VIEW_3D", "TOPBAR", "STATUSBAR"}]
        if extra:
            extra[0].type = "OUTLINER"
        else:
            area = max(win.screen.areas, key=lambda a: a.width * a.height)
            with ctx.temp_override(window=win, screen=win.screen, area=area, region=area.regions[-1]):
                assert ops.screen.area_split(direction="VERTICAL", factor=.3) == {"FINISHED"}
            win.screen.areas[-1].type = "OUTLINER"
        bpy.app.timers.register(guard(setup), first_interval=.5)

    if opt.gui:
        bpy.app.timers.register(guard(layout), first_interval=4)
    else:
        setup()
