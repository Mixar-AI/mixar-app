# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run in an isolated factory session with -P, optionally --background.

MIXAR_PER_TAB_UNDO=1 Mixar --background --factory-startup --python-exit-code 1 \
  -P tests/qa/undo_coverage_e2e.py -- --objects 512 --out /tmp/coverage

Each case reopens the same generated file. Never run against an artist session.
The expected states are frozen JSON, independent of the undo stack and RNA.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter_ns
import traceback

CASES = (
    "move", "rotate", "scale", "selection", "active", "hide_viewport", "hide_render",
    "ray_visibility", "rename", "parent", "modifier_add", "modifier_remove", "modifier_value",
    "material_value", "material_assign", "material_node", "keyframe", "frame", "edit_mesh",
    "add", "duplicate_linked", "duplicate_full", "delete", "delete_many", "move_collection",
    "new_collection", "light", "camera", "world", "render", "view_layer", "property",
    "shape_key", "constraint", "switch_tab", "material_permute", "reader_then_move",
)


EXPECTED_IN_PLACE = frozenset({
    "move", "rotate", "scale", "selection", "active", "hide_viewport", "hide_render",
    "ray_visibility", "rename", "parent", "modifier_add", "modifier_remove", "modifier_value", "material_value", "material_node",
    "material_assign", "frame", "light", "camera", "world", "render", "view_layer", "property",
    "shape_key", "constraint", "switch_tab", "material_permute",
})


def show(scene):
    w = window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        w.scene = scene
    assert window().scene == scene
    window().view_layer.update()


def window():
    return bpy.data.window_managers[0].windows[0]


def operator(op, **kw):
    # A Scene/ViewLayer override would retain a freed pointer across a reader walk.
    w = window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        result = op(**kw)
    if result != {'FINISHED'}:
        raise RuntimeError(f'{op} returned {result}')


def push(label):
    window().view_layer.update()
    wm = bpy.data.window_managers[0]
    if label in {"foreign baseline", "foreign edit", "before switch_tab", "after switch_tab"}:
        # Initialize the background stack once with ed.undo_push. Pin each
        # subsequent checkpoint to the displayed tab even outside an event.
        if label != "foreign baseline":
            assert wm.mixar_undo_push(label, scene=window().scene), label
        else:
            operator(bpy.ops.ed.undo_push, message=label)
        newest = json.loads(wm.mixar_undo_history)["steps"][0]
        assert newest["tab_uid"] == window().scene.session_uid, (label, newest)
    else:
        operator(bpy.ops.ed.undo_push, message=label)


def history():
    data = json.loads(bpy.data.window_managers[0].mixar_undo_history)
    assert data['enabled'], 'Set MIXAR_PER_TAB_UNDO=1'
    return next(row for row in data['steps'] if row['cursor'])


def build(path, count):
    if bpy.data.filepath or bpy.data.is_dirty:
        raise RuntimeError("Use a fresh isolated --factory-startup session")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    w = window()
    s = w.scene
    s.name = "Main"
    s.world = bpy.data.worlds.new("Sky")
    group = bpy.data.collections.new("Group")
    s.collection.children.link(group)

    def link(name, data):
        obj = bpy.data.objects.new(name, data)
        s.collection.objects.link(obj)
        return obj

    mesh = bpy.data.meshes.new("Triangle")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    a = link("Subject", mesh)
    b = link("Other", mesh.copy())
    for i in range(count - 4):
        link(f"Extra{i:06}", mesh.copy()).location.x = i + 3
    link("Lamp", bpy.data.lights.new("Light", 'POINT'))
    s.camera = link("Camera", bpy.data.cameras.new("Camera"))
    a.data.materials.append(bpy.data.materials.new("Paint"))
    b.data.materials.append(bpy.data.materials.new("Second"))
    a.modifiers.new("Edge", "BEVEL").width = 0.05
    b.shape_key_add(name="Basis")
    b.shape_key_add(name="Raise").data[0].co.z = 1
    con = b.constraints.new('COPY_LOCATION')
    con.target = a
    con.influence = 0.8
    w.view_layer.update()
    w.view_layer.objects.active = a
    a.select_set(True, view_layer=w.view_layer)
    b.select_set(True, view_layer=w.view_layer)
    w.view_layer.update()
    assert len(s.objects) == count
    assert bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False,
                                       thumbnail=False) == {'FINISHED'}


def socket():
    tree = bpy.data.materials["Paint"].node_tree
    return next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED').inputs['Roughness']


def prepare(case):
    w = window()
    if case == "material_permute":
        bpy.data.meshes["Triangle"].materials.append(bpy.data.materials["Second"])
    if case == "edit_mesh":
        bpy.data.objects["Other"].select_set(False, view_layer=w.view_layer)
        operator(bpy.ops.object.mode_set, mode='EDIT')
    if case == "switch_tab":
        other = bpy.data.scenes.new("Second tab")
        other.collection.objects.link(bpy.data.objects.new("Foreign", None))
        main = w.scene
        show(other)
        push("foreign baseline")
        show(main)
    push("before " + case)


def edit(case):
    w = window()
    s, layer = w.scene, w.view_layer
    a, b = s.objects["Subject"], s.objects["Other"]
    if case in {"move", "switch_tab", "reader_then_move"}:
        a.location.x += 3
    elif case == "rotate":
        a.rotation_euler.y += 0.4
    elif case == "scale":
        a.scale.z *= 2
    elif case == "selection":
        b.select_set(False, view_layer=layer)
    elif case == "active":
        layer.objects.active = b
    elif case == "hide_viewport":
        b.hide_viewport = True
    elif case == "hide_render":
        b.hide_render = True
    elif case == "ray_visibility":
        b.visible_camera = False
    elif case == "rename":
        a.name = "Renamed"
    elif case == "parent":
        a.parent = s.objects["Extra000000"]
    elif case == "modifier_add":
        a.modifiers.new("Thickness", 'SOLIDIFY')
    elif case == "modifier_remove":
        a.modifiers.remove(a.modifiers["Edge"])
    elif case == "modifier_value":
        a.modifiers["Edge"].width = 0.21
    elif case == "material_value":
        bpy.data.materials["Paint"].roughness = 0.73
    elif case == "material_assign":
        # Keep Paint owned in both snapshots.
        a.data.materials.append(b.data.materials[0])
    elif case == "material_permute":
        slots = a.data.materials
        slots[0], slots[1] = slots[1], slots[0]
    elif case == "material_node":
        socket().default_value = 0.79
    elif case == "keyframe":
        assert a.keyframe_insert(data_path="location", index=0)
    elif case == "frame":
        s.frame_set(s.frame_current + 4)
    elif case == "edit_mesh":
        import bmesh
        bm = bmesh.from_edit_mesh(a.data)
        for v in bm.verts:
            v.co.z += 1
        bmesh.update_edit_mesh(a.data)
    elif case == "add":
        s.collection.objects.link(bpy.data.objects.new("Added", None))
    elif case in {"duplicate_linked", "duplicate_full"}:
        copy = a.copy()
        if case == "duplicate_full":
            copy.data = a.data.copy()
        copy.name = "Duplicate"
        s.collection.objects.link(copy)
    elif case in {"delete", "delete_many"}:
        extra = sorted(o.name for o in s.objects if o.name.startswith("Extra"))
        n = 1 if case == "delete" else max(2, len(extra) // 4)
        bpy.data.batch_remove(ids=[bpy.data.objects[name] for name in extra[:n]])
    elif case == "move_collection":
        bpy.data.collections["Group"].objects.link(a)
        s.collection.objects.unlink(a)
    elif case == "new_collection":
        s.collection.children.link(bpy.data.collections.new("New"))
    elif case == "light":
        s.objects["Lamp"].data.energy += 12
    elif case == "camera":
        s.camera.data.lens += 9
    elif case == "world":
        s.world.color[0] = 0.25
    elif case == "render":
        s.render.resolution_x += 20
    elif case == "view_layer":
        layer.use = not layer.use
    elif case == "property":
        a["test_value"] = {"items": [2, 3, 5]}
    elif case == "shape_key":
        b.data.shape_keys.key_blocks["Raise"].value = 0.65
    elif case == "constraint":
        b.constraints[0].influence = 0.25
    else:
        raise ValueError(case)


def snapshot():
    w = window()
    s, layer = w.scene, w.view_layer
    a = s.objects.get("Subject") or s.objects["Renamed"]
    b = s.objects["Other"]
    if a.mode == 'EDIT':
        import bmesh
        vertices = sorted(tuple(v.co) for v in bmesh.from_edit_mesh(a.data).verts)
    else:
        # RNA vertex iteration would silently detach the pinned positions.
        import bmesh
        bm = bmesh.new(use_operators=False)
        try:
            bm.from_mesh(a.data)
            vertices = sorted(tuple(v.co) for v in bm.verts)
        finally:
            bm.free()
    action = a.animation_data and a.animation_data.action
    animation = None
    if action:
        from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot
        bag = animdata_get_channelbag_for_assigned_slot(a.animation_data)
        animation = [(fc.data_path, fc.array_index, [tuple(k.co) for k in fc.keyframe_points])
                     for fc in bag.fcurves]
    # Hash the complete population instead of retaining N wrappers or writing
    # N repeated rows for each of the four measurements.
    population = sorted((o.name, getattr(o.data, "name", None), tuple(o.location),
                         o.select_get(view_layer=layer)) for o in s.objects)
    foreign = bpy.data.objects.get("Foreign")
    graph = layer.depsgraph
    result = dict(
        population=hashlib.sha256(json.dumps(population).encode()).hexdigest(),
        count=len(s.objects), name=a.name, scene=s.name, active=getattr(layer.objects.active, 'name', None),
        transform=[tuple(a.location), tuple(a.rotation_euler), tuple(a.scale)],
        delta_scale=tuple(a.delta_scale), units=s.unit_settings.scale_length,
        fake_user=a.data.use_fake_user,
        evaluated=[tuple(row) for row in a.evaluated_get(graph).matrix_world],
        other_evaluated=None if b.hide_viewport else tuple(b.evaluated_get(graph).matrix_world.translation),
        visibility=[b.hide_viewport, b.hide_render, b.visible_camera],
        parent=getattr(a.parent, 'name', None), mode=a.mode, vertices=vertices,
        modifiers=[(m.name, m.type, getattr(m, 'width', None)) for m in a.modifiers],
        material_users={m.name: m.users for m in bpy.data.materials if m.name in {"Paint", "Second"}},
        object_slots=[(slot.link, slot.name) for slot in a.material_slots],
        slots=[m.name for m in a.data.materials], material=bpy.data.materials["Paint"].roughness,
        socket=socket().default_value, frame=s.frame_current,
        animation=animation,
        collections=sorted(c.name for c in s.collection.children),
        memberships=sorted(c.name for c in a.users_collection),
        light=s.objects["Lamp"].data.energy, camera=s.camera.data.lens if s.camera else None,
        sky=tuple(s.world.color),
        width=s.render.resolution_x, layer=layer.use, prop=list(a["test_value"]["items"]) if
        "test_value" in a else None, key=b.data.shape_keys.key_blocks["Raise"].value,
        constraint=b.constraints[0].influence, foreign=foreign.location.x if foreign else None,
    )
    return json.loads(json.dumps(result, allow_nan=False))


def run_case(case, path, out, record, *, oracle=False):
    assert bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
    prepare(case)
    before = snapshot()
    edit(case)
    start = perf_counter_ns()
    push("after " + case)
    record['push_and_update_ms'] = (perf_counter_ns() - start) / 1e6
    if case == "switch_tab":
        main = window().scene
        show(bpy.data.objects["Foreign"].users_scene[0])
        bpy.data.objects["Foreign"].location.x = 19
        push("foreign edit")
        show(main)
        before['foreign'] = 19
    after = snapshot()
    if case == 'keyframe':
        assert after['animation'] and after['animation'][0][2]
    assert before != after, f"{case} made no observable change"
    saved = out / (case + ".json")
    saved.write_text(json.dumps({'undo': before, 'redo': after}, indent=2))
    if case == "reader_then_move":
        # Force the native reader with an unsupported modifier type.
        # Unit and delta scale changes alone are both supported.
        bpy.data.objects["Subject"].modifiers.new("Unpushed", "MIRROR")
        # Require a real mesh read as well, including relocation of Mesh.mat.
        bpy.data.meshes["Triangle"].use_fake_user = True
        window().scene.unit_settings.scale_length = 10
        bpy.data.objects["Subject"].delta_scale.y = 2
        window().view_layer.update()
    for op, expected in json.loads(saved.read_text()).items():
        if os.getenv("MIXAR_UNDO_PROFILE") == "1":
            print(f"UNDO_WALK {case} {op}", file=sys.stderr, flush=True)
        start = perf_counter_ns()
        operator(getattr(bpy.ops.ed, op))
        decoded = perf_counter_ns()
        window().view_layer.update()
        end = perf_counter_ns()
        if os.getenv("MIXAR_UNDO_PROFILE") == "1":
            print(f"UNDO_END {case} {op} python_ms={(decoded-start)/1e6:.3f} "
                  f"update_ms={(end-decoded)/1e6:.3f}", file=sys.stderr, flush=True)
        row = history()
        got = snapshot()
        diff = {k: [expected[k], v] for k, v in got.items() if v != expected[k]}
        record[op] = dict(ms=(decoded-start)/1e6, update_ms=(end-decoded)/1e6,
                          total_ms=(end-start)/1e6, step=row['name'], type=row['type'],
                          reused=row.get('last_reused', 0), read_types=row.get("read_types", {}),
                          live_batch=row.get("live_batch", False),
                          state=hashlib.sha256(json.dumps(got, sort_keys=True).encode()).hexdigest(),
                          in_place=row['translation_in_place'], reread=row['last_reread'],
                          declined=row['declined'] if row['memfile'] else 'mode step', diff=diff)
    assert not record['undo']['diff'] and not record['redo']['diff'], record
    if oracle:
        return
    for op in ("undo", "redo"):
        walk = record[op]
        types = walk["read_types"]
        assert sum(types.values()) == walk["reread"], walk
        if case in {"add", "duplicate_linked", "duplicate_full", "delete", "delete_many",
                    "move_collection", "new_collection", "keyframe", "reader_then_move"}:
            allowed = {"SC", "OB", "ME"}
            if case in {"move_collection", "new_collection"}:
                allowed.add("GR")
            if case == "keyframe":
                allowed.add("AC")
            assert set(types) <= allowed, (case, op, types)
            if case in {"add", "duplicate_linked", "duplicate_full", "delete", "new_collection"}:
                assert walk["live_batch"] or walk["in_place"], (case, op, walk)
    if case == "reader_then_move":
        assert not record["undo"]["in_place"] and record["undo"]["reread"], record
        assert record["redo"]["in_place"] and not record["redo"]["reread"], record
    # Bound the untouched work independently of the runtime graph's patch decision.
    if case in {"add", "delete", "delete_many", "new_collection", "duplicate_full",
                "duplicate_linked", "move_collection", "keyframe"} and before.get("count", 0) >= 128:
        surviving = min(before["count"], after["count"])
        for op in ("undo", "redo"):
            assert record[op]["reused"] >= surviving - 8, record[op]
    if case in EXPECTED_IN_PLACE:
        for op in ("undo", "redo"):
            walk = record[op]
            if not walk["in_place"] or walk["reread"]:
                raise AssertionError(f"{case} {op} expected in place, got {walk}")


def summary(results):
    def cell(rec, direction):
        if direction not in rec:
            return "ERROR"
        r = rec[direction]
        outcome = "DIFF" if r['diff'] else "in place" if r["in_place"] else (
            "batch " + r["declined"] if r["live_batch"] else r["declined"])
        return f"{r['total_ms']:7.1f} {r['reread']:6d} {outcome[:42]}"

    print(f"{'case (* required)':21} {'undo ms    read  result':58} redo ms    read  result")
    for case, rec in results.items():
        label = case + ("*" if case in EXPECTED_IN_PLACE else "")
        print(f"{label:21} {cell(rec, 'undo'):58} {cell(rec, 'redo')}")
        if 'error' in rec:
            print("  ", rec['error'].splitlines()[-1][:180])
    print(flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--diagnose', action='store_true',
                        help='Log the first differing member of each changed ID to stderr')
    parser.add_argument('--sequences', action='store_true',
                        help='Replay branching and shuffled structural edits against the reader')
    parser.add_argument('--presses', action='store_true', help='Compare per-press reader and graph work')
    parser.add_argument('--modes', action='store_true', help='Compare mode bystanders to the reader')
    parser.add_argument('--inventory', action='store_true',
                        help='Check reader round trips for every RNA ID collection and modifier')
    parser.add_argument('--review', action='store_true',
                        help='Compare silent edits, failures and lifetime cases with stock reads')
    parser.add_argument('--seed', type=int, default=9037)
    parser.add_argument('--objects', type=int, default=512)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--case', choices=CASES, action='append')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    if args.diagnose:
        os.environ['MIXAR_UNDO_DIFF'] = '1'
        os.environ['MIXAR_UNDO_TRACE_IDS'] = '1'
        import runpy
        runpy.run_path(str(Path(__file__).with_name("undo_callback_profile.py")))["install"](bpy)
    if args.objects < 6:
        parser.error('at least six objects required')
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "coverage.mixar"
        build(path, args.objects)
        if args.presses:
            import runpy
            from types import SimpleNamespace
            if args.objects < 128:
                parser.error('press work bounds need at least 128 objects')
            module = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))
            module["presses"](SimpleNamespace(**globals()), path, out)
            return
        if args.modes:
            import runpy
            from types import SimpleNamespace
            env = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))["environment"]
            module = runpy.run_path(str(Path(__file__).with_name("undo_mode_cases.py")))
            module["run"](SimpleNamespace(**globals(), env=env), path)
            return
        if args.review:
            import runpy
            from types import SimpleNamespace
            module = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))
            module["run"](SimpleNamespace(**globals()), path, out, args.seed)
            # load_ui=False retains UI data which can keep a linked ID alive.
            bpy.ops.wm.read_factory_settings(use_empty=True)
        if args.sequences or args.review:
            import runpy
            from types import SimpleNamespace
            module = runpy.run_path(str(Path(__file__).with_name("undo_walk_sequences.py")))
            module["run"](SimpleNamespace(**globals()), path, out, args.seed)
            bpy.ops.wm.read_factory_settings(use_empty=True)
        if args.inventory:
            import runpy
            from types import SimpleNamespace
            module = runpy.run_path(str(Path(__file__).with_name("undo_reader_inventory.py")))
            module["run"](SimpleNamespace(**globals()), path, out)
            bpy.ops.wm.read_factory_settings(use_empty=True)
        for case in args.case or CASES:
            record = results[case] = {}
            try:
                import runpy
                env = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))["environment"]
                print(f"UNDO_CASE {case}", file=sys.stderr, flush=True)
                reader = {}
                with env(MIXAR_UNDO_REFERENCE="1", MIXAR_UNDO_SERIAL="1"):
                    run_case(case, path, out, reader, oracle=True)
                with env(MIXAR_UNDO_REFERENCE="0"):
                    run_case(case, path, out, record)
                for op in ("undo", "redo"):
                    assert record[op]["state"] == reader[op]["state"], (case, op, record, reader)
            except Exception:
                record['error'] = traceback.format_exc()

            walks = [r[k] for r in results.values() for k in ('undo', 'redo') if k in r]
            report = dict(objects=args.objects, walks=len(walks), in_place=sum(
                r['in_place'] for r in walks), results=results)
            (out / 'coverage.json').write_text(json.dumps(report, indent=2))
    summary(results)
    print(f"{report['in_place']}/{report['walks']} walks in place", flush=True)
    if any('error' in r for r in results.values()):
        raise RuntimeError(f"Undo coverage failed. See {out / 'coverage.json'}")


if __name__ == '__main__':
    import bpy
    if '--presses' in sys.argv and not bpy.app.background:
        def timer():
            try:
                main()
            except BaseException:
                traceback.print_exc()
                sys.stderr.flush()
                os._exit(1)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0)
        bpy.app.timers.register(timer, persistent=True)
    else:
        main()
